"""评测任务分发层：inline 线程池（默认）或 RQ + Redis 分布式队列。

两种后端共用 jobs.execute_job，任务状态始终以 eval_jobs 表为准：
Redis 只负责把任务送到 worker，API 查询不依赖 RQ 的任务状态。
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from . import config, observability

_INLINE_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="claimflow-eval")
_INLINE_LOCK = threading.Lock()
_INLINE_PENDING = 0


def rq_job_id(job_id):
    # RQ 只允许字母、数字、下划线和短横线，不能直接用 eval_jobs 的 id 作为前缀拼接。
    return f"claimflow-eval-{job_id}"


def _redis_connection():
    from redis import Redis

    return Redis.from_url(config.redis_url())


def _run_inline(job_id, payload):
    global _INLINE_PENDING
    with _INLINE_LOCK:
        _INLINE_PENDING = max(0, _INLINE_PENDING - 1)
    from .jobs import execute_job

    execute_job(job_id, payload)


def queue_depth():
    """当前排队任务数：inline 统计未开始执行的提交，rq 读取队列长度；不可用返回 -1。"""
    if config.queue_backend() != "rq":
        with _INLINE_LOCK:
            return _INLINE_PENDING
    try:
        from rq import Queue

        return len(Queue(config.queue_name(), connection=_redis_connection()))
    except Exception:
        return -1


def dispatch(job_id, payload):
    global _INLINE_PENDING
    from .jobs import execute_job

    if config.queue_backend() == "rq":
        from rq import Queue

        queue = Queue(config.queue_name(), connection=_redis_connection())
        job = queue.enqueue(
            execute_job,
            job_id,
            payload,
            job_id=rq_job_id(job_id),
            job_timeout=config.job_timeout(),
            result_ttl=86400,
            failure_ttl=86400,
            description=f"claimflow eval {payload.get('mode', 'rules')} limit={payload.get('limit')}",
        )
        observability.log_event("eval.dispatched", backend="rq", job_id=job_id, rq_job_id=job.id)
        return

    observability.log_event("eval.dispatched", backend="inline", job_id=job_id)
    with _INLINE_LOCK:
        _INLINE_PENDING += 1
    try:
        _INLINE_EXECUTOR.submit(_run_inline, job_id, payload)
    except Exception:
        with _INLINE_LOCK:
            _INLINE_PENDING = max(0, _INLINE_PENDING - 1)
        raise


def cancel_pending(job_id):
    """尽力把还在 RQ 队列里的任务移除；已开始或已结束返回 False。"""
    if config.queue_backend() != "rq":
        return False
    try:
        from rq.job import Job

        job = Job.fetch(rq_job_id(job_id), connection=_redis_connection())
        status = job.get_status()
        status = getattr(status, "value", status)
        if status == "queued":
            job.cancel()
            return True
    except Exception as exc:
        observability.log_event("eval.cancel_dequeue_failed", job_id=job_id, error=str(exc))
    return False


def ping():
    """健康检查：inline 直接返回 inline，rq 模式返回 Redis 连通性。"""
    if config.queue_backend() != "rq":
        return "inline"
    try:
        _redis_connection().ping()
        return "ok"
    except Exception:
        return "unavailable"
