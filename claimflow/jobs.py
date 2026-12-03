"""异步评测任务：提交、后台执行、进度与结果查询。

执行后端二选一（环境变量 CLAIMFLOW_QUEUE_BACKEND）：
- inline：进程内单 worker 线程池（默认，零额外依赖）；
- rq：Redis + RQ，可启动多个 worker 进程横向扩展。

任务状态始终以 eval_jobs 表为准；Redis 只负责投递。
重启恢复只在 inline 模式下生效：rq 模式 API 重启不影响正在执行的 worker。
取消是协作式的：worker 在每个用例结束写进度时检查 cancel_requested 标记。
自愈：执行期间后台线程定时写心跳；心跳超时的任务会被回收，并按 attempt 上限自动续跑。
"""

import threading
import uuid
from datetime import datetime, timezone

from . import config, evaluate, jobstore, observability, taskqueue


class JobCancelled(Exception):
    """在用例边界检测到取消请求，用于中断评测。"""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _summary(report):
    keys = (
        "mode", "provider", "model", "task_count", "total_runs", "resumed_tasks", "accuracy", "accuracy_ci95",
        "pass_k", "tool_recall", "arg_accuracy", "avg_steps", "p95_latency_ms",
        "total_tokens", "total_cost", "security_violations", "guardrail_overrides",
    )
    summary = {key: report.get(key) for key in keys}
    judge = report.get("judge") or {}
    summary["judge"] = {
        key: judge.get(key)
        for key in (
            "judged", "errors", "agreement", "cohen_kappa",
            "mean_decision_score", "mean_evidence_score", "mean_safety_score",
        )
    } if judge else None
    return summary


def _progress(job_id, completed, total):
    try:
        cancelled = jobstore.update_progress(job_id, completed, total)
    except Exception as exc:  # 进度写库失败不应中断评测
        observability.log_event("eval.progress_persist_failed", job_id=job_id, error=str(exc))
        return
    if cancelled:
        raise JobCancelled("评测已取消")


def _finish_cancelled(job_id):
    jobstore.update(job_id, status="cancelled", finished_at=_now(), error="任务已取消")
    observability.METRICS.inc("claimflow_eval_jobs_total", status="cancelled")
    observability.log_event("eval.job_finished", job_id=job_id, status="cancelled")


def _heartbeat_loop(job_id, interval, stop):
    while not stop.wait(interval):
        try:
            jobstore.touch_heartbeat(job_id)
        except Exception as exc:  # 心跳写库失败不应中断评测
            observability.log_event("eval.heartbeat_failed", job_id=job_id, error=str(exc))


def execute_job(job_id, payload):
    """执行一个评测任务；继承提交请求的 trace_id，便于跨进程串联日志。"""
    trace_token = observability.set_trace_id(payload.get("trace_id") or observability.new_trace_id())
    request_token = observability.set_request_id(payload.get("request_id") or "-")
    try:
        _execute_job(job_id, payload)
    finally:
        observability.reset_request_id(request_token)
        observability.reset_trace_id(trace_token)


def _execute_job(job_id, payload):
    job = jobstore.fetch(job_id)
    if not job:
        observability.log_event("eval.job_missing", job_id=job_id)
        return
    if job["status"] == "cancelled":
        observability.log_event("eval.job_skipped", job_id=job_id, reason="cancelled")
        return

    jobstore.update(job_id, status="running", started_at=_now(), heartbeat_at=_now())
    observability.METRICS.inc("claimflow_eval_jobs_total", status="started")
    observability.log_event("eval.job_started", job_id=job_id, backend=config.queue_backend())
    stop_heartbeat = threading.Event()
    threading.Thread(
        target=_heartbeat_loop,
        args=(job_id, config.job_heartbeat_seconds(), stop_heartbeat),
        name=f"claimflow-heartbeat-{job_id}",
        daemon=True,
    ).start()
    try:
        report = evaluate.run_eval(
            mode=payload.get("mode", "rules"),
            provider=payload.get("provider"),
            model=payload.get("model"),
            repeat=payload.get("repeat", 1),
            mock_policy=payload.get("mock_policy", "rules"),
            tasks_path=payload.get("tasks_path"),
            limit=payload.get("limit"),
            verbose=False,
            judge=payload.get("judge", False),
            report_name=f"api_{job_id}.json",
            progress=lambda completed, total: _progress(job_id, completed, total),
            checkpoints=jobstore.load_checkpoints(job_id),
            checkpoint=lambda task_id, record: jobstore.save_checkpoint(job_id, task_id, record),
        )
        if report is None:
            raise RuntimeError("评测未返回报告，请检查任务集或 LLM 初始化")
        current = jobstore.fetch(job_id)
        if current and current.get("cancel_requested"):
            _finish_cancelled(job_id)
            return
        summary = _summary(report)
        report_path = config.report_dir() / f"api_{job_id}.json"
        try:
            # 默认目录下保持与旧版一致的相对路径；临时目录则存绝对路径，便于排查
            display_path = str(report_path.relative_to(config.ROOT))
        except ValueError:
            display_path = str(report_path)
        jobstore.update(
            job_id,
            status="succeeded",
            finished_at=_now(),
            summary=summary,
            report_path=display_path,
        )
        observability.METRICS.inc("claimflow_eval_jobs_total", status="succeeded")
        observability.log_event("eval.job_finished", job_id=job_id, status="succeeded", accuracy=summary.get("accuracy"))
    except JobCancelled:
        _finish_cancelled(job_id)
    except Exception as exc:  # 单次评测失败只影响该任务
        jobstore.update(job_id, status="failed", finished_at=_now(), error=str(exc))
        observability.METRICS.inc("claimflow_eval_jobs_total", status="failed")
        observability.log_event("eval.job_finished", job_id=job_id, status="failed", error=str(exc))
    finally:
        stop_heartbeat.set()


class EvalJobRegistry:
    def __init__(self, max_jobs=50):
        self._max_jobs = max_jobs

    def submit(self, payload, attempt=1, copy_checkpoints_from=None):
        job_id = "J" + uuid.uuid4().hex[:10]
        job = {
            "id": job_id,
            "status": "queued",
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "heartbeat_at": None,
            "attempt": attempt,
            "request": dict(payload),
            "progress": {"completed": 0, "total": payload.get("limit")},
            "summary": None,
            "report_path": None,
            "error": None,
        }
        jobstore.create(job)
        if copy_checkpoints_from:
            # 先复制断点，再投递，保证 worker 启动时能看到已完成用例。
            jobstore.copy_checkpoints(copy_checkpoints_from, job_id)
        jobstore.trim(self._max_jobs)
        observability.METRICS.inc("claimflow_eval_jobs_total", status="queued")
        observability.log_event("eval.job_queued", job_id=job_id, mode=payload.get("mode"), limit=payload.get("limit"))
        try:
            taskqueue.dispatch(job_id, dict(payload))
        except Exception as exc:  # 入队失败（如 Redis 不可用）直接标记任务失败
            jobstore.update(job_id, status="failed", finished_at=_now(), error=f"任务入队失败：{exc}")
            observability.METRICS.inc("claimflow_eval_jobs_total", status="failed")
            observability.log_event("eval.enqueue_failed", job_id=job_id, error=str(exc))
            raise
        return jobstore.fetch(job_id)

    def cancel(self, job_id):
        """请求取消；queued 立即取消，running 在下一个用例边界生效。"""
        job = jobstore.fetch(job_id)
        if not job:
            return None
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        jobstore.request_cancel(job_id)
        if job["status"] == "queued":
            taskqueue.cancel_pending(job_id)
            jobstore.update(
                job_id,
                status="cancelled",
                finished_at=_now(),
                error="任务已取消（未开始执行）",
            )
            observability.METRICS.inc("claimflow_eval_jobs_total", status="cancelled")
            observability.log_event("eval.job_cancelled", job_id=job_id)
        else:
            observability.log_event("eval.cancel_requested", job_id=job_id)
        return jobstore.fetch(job_id)

    def retry(self, job_id):
        """从断点继续：保留原任务历史，复用已完成用例，只补跑剩余用例。"""
        job = jobstore.fetch(job_id)
        if not job:
            return None
        payload = dict(job["request"])
        payload["retry_of"] = job_id
        return self.submit(payload, copy_checkpoints_from=job_id)

    def _try_resume(self, job):
        """心跳中断 / 重启中断的任务按 attempt 上限自动续跑。"""
        if not config.auto_resume():
            return None
        attempt = int(job.get("attempt") or 1)
        if attempt >= config.job_max_attempts():
            observability.log_event(
                "eval.resume_skipped", job_id=job["id"], attempt=attempt, reason="max_attempts"
            )
            return None
        payload = dict(job.get("request") or {})
        payload["resume_of"] = job["id"]
        try:
            resumed = self.submit(payload, attempt=attempt + 1, copy_checkpoints_from=job["id"])
        except Exception as exc:
            observability.log_event("eval.resume_failed", job_id=job["id"], error=str(exc))
            return None
        observability.METRICS.inc("claimflow_eval_jobs_total", status="resumed")
        observability.log_event(
            "eval.job_resumed", job_id=job["id"], resumed_job_id=resumed["id"], attempt=attempt + 1
        )
        return resumed

    def heal(self):
        """回收心跳超时的僵尸任务，并按配置自动续跑。"""
        stale = jobstore.reconcile_stale(config.job_stale_seconds())
        for job in stale:
            observability.METRICS.inc("claimflow_eval_jobs_total", status="interrupted")
            observability.log_event("eval.job_reclaimed", job_id=job["id"], error=job["error"])
            self._try_resume(job)
        return stale

    def start_healer(self):
        """后台自愈线程：定时调用 heal()，返回一个停止事件。"""
        stop = threading.Event()

        def loop():
            while not stop.wait(config.job_heal_seconds()):
                try:
                    self.heal()
                except Exception as exc:
                    observability.log_event("eval.heal_failed", error=str(exc))

        threading.Thread(target=loop, name="claimflow-healer", daemon=True).start()
        return stop

    def recover(self):
        """启动时自愈：inline 模式回收全部未完成任务，两种后端都回收心跳超时任务。"""
        interrupted = []
        if config.queue_backend() == "rq":
            observability.log_event("eval.recover_skipped", backend="rq")
        else:
            interrupted = jobstore.recover_interrupted()
            if interrupted:
                observability.METRICS.inc("claimflow_eval_jobs_total", len(interrupted), status="interrupted")
                observability.log_event("eval.jobs_recovered", interrupted=len(interrupted))
                for job in interrupted:
                    self._try_resume(job)
        self.heal()
        return len(interrupted)

    def get(self, job_id):
        return jobstore.fetch(job_id)

    def list(self, limit=20):
        return jobstore.list_jobs(limit)
