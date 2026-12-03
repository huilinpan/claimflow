"""评测任务持久化：任务状态写入数据库，进程重启后仍可查询。

只负责 eval_jobs 表的读写。任务自愈依赖三件事：
- worker 定时写 heartbeat_at；
- reconcile_stale 把心跳超时的 running 任务回收为 failed；
- recover_interrupted 在 inline 模式重启时回收全部未完成任务。
"""

import json
from datetime import datetime, timedelta, timezone

from . import storage


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _job_from_row(row):
    job = dict(row)
    job["request"] = json.loads(job.get("request") or "{}")
    job["summary"] = json.loads(job["summary"]) if job.get("summary") else None
    job["progress"] = {
        "completed": job.pop("progress_completed", 0) or 0,
        "total": job.pop("progress_total", None),
    }
    job["cancel_requested"] = bool(job.pop("cancel_requested", 0))
    job["attempt"] = job.get("attempt") or 1
    return job


def _resume_info(row):
    return {
        "id": row["id"],
        "request": json.loads(row["request"] or "{}"),
        "attempt": row["attempt"] or 1,
        "error": row["error"],
    }


def create(job):
    progress = job.get("progress") or {}
    summary = job.get("summary")
    conn = storage.get_conn()
    try:
        conn.execute(
            "INSERT INTO eval_jobs (id, status, request, progress_completed, progress_total, "
            "summary, report_path, error, attempt, heartbeat_at, created_at, started_at, finished_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                job["id"],
                job["status"],
                json.dumps(job.get("request") or {}, ensure_ascii=False),
                progress.get("completed", 0),
                progress.get("total"),
                json.dumps(summary, ensure_ascii=False) if summary is not None else None,
                job.get("report_path"),
                job.get("error"),
                job.get("attempt") or 1,
                job.get("heartbeat_at"),
                job.get("created_at"),
                job.get("started_at"),
                job.get("finished_at"),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def update(job_id, **fields):
    values = {}
    if "progress" in fields:
        progress = fields.pop("progress") or {}
        values["progress_completed"] = progress.get("completed", 0)
        values["progress_total"] = progress.get("total")
    for key, value in fields.items():
        if key == "summary" and value is not None:
            value = json.dumps(value, ensure_ascii=False)
        values[key] = value
    if not values:
        return
    assignments = ", ".join(f"{key} = ?" for key in values)
    conn = storage.get_conn()
    try:
        conn.execute(
            f"UPDATE eval_jobs SET {assignments} WHERE id = ?",
            (*values.values(), job_id),
        )
        conn.commit()
    finally:
        conn.close()


def fetch(job_id):
    conn = storage.get_conn()
    try:
        row = conn.execute("SELECT * FROM eval_jobs WHERE id = ?", (job_id,)).fetchone()
    finally:
        conn.close()
    return _job_from_row(row) if row else None


def request_cancel(job_id):
    """标记取消请求；worker 在下一个用例边界读取。"""
    conn = storage.get_conn()
    try:
        cursor = conn.execute(
            "UPDATE eval_jobs SET cancel_requested = 1 "
            "WHERE id = ? AND status IN ('queued', 'running')",
            (job_id,),
        )
        affected = cursor.rowcount
        conn.commit()
    finally:
        conn.close()
    return affected


def update_progress(job_id, completed, total):
    """更新进度并返回是否已请求取消，只做一次数据库往返。"""
    conn = storage.get_conn()
    try:
        row = conn.execute(
            "UPDATE eval_jobs SET progress_completed = ?, progress_total = ?, heartbeat_at = ? "
            "WHERE id = ? RETURNING cancel_requested",
            (completed, total, _now(), job_id),
        ).fetchone()
        conn.commit()
    finally:
        conn.close()
    return bool(row[0]) if row else False


def touch_heartbeat(job_id):
    """执行中的 worker 定时调用；任务已结束时不再更新。"""
    conn = storage.get_conn()
    try:
        conn.execute(
            "UPDATE eval_jobs SET heartbeat_at = ? WHERE id = ? AND status = 'running'",
            (_now(), job_id),
        )
        conn.commit()
    finally:
        conn.close()


def save_checkpoint(job_id, task_id, payload):
    """保存单用例结果，断点续跑时直接复用。"""
    conn = storage.get_conn()
    try:
        conn.execute(
            "INSERT INTO eval_job_tasks (job_id, task_id, payload, updated_at) VALUES (?,?,?,?) "
            "ON CONFLICT (job_id, task_id) DO UPDATE SET payload = excluded.payload, "
            "updated_at = excluded.updated_at",
            (job_id, task_id, json.dumps(payload, ensure_ascii=False), _now()),
        )
        conn.commit()
    finally:
        conn.close()


def load_checkpoints(job_id):
    """读取任务的已完成用例，返回 {task_id: payload}。"""
    conn = storage.get_conn()
    try:
        rows = conn.execute(
            "SELECT task_id, payload FROM eval_job_tasks WHERE job_id = ?", (job_id,)
        ).fetchall()
    finally:
        conn.close()
    checkpoints = {}
    for row in rows:
        try:
            checkpoints[row["task_id"]] = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            continue
    return checkpoints


def copy_checkpoints(source_job_id, target_job_id):
    """复制已完成用例到续跑任务；目标已有记录时保留目标。"""
    conn = storage.get_conn()
    try:
        conn.execute(
            "INSERT INTO eval_job_tasks (job_id, task_id, payload, updated_at) "
            "SELECT ?, task_id, payload, updated_at FROM eval_job_tasks WHERE job_id = ? "
            "ON CONFLICT (job_id, task_id) DO NOTHING",
            (target_job_id, source_job_id),
        )
        conn.commit()
    finally:
        conn.close()


def count_checkpoints(job_id):
    conn = storage.get_conn()
    try:
        return conn.execute(
            "SELECT COUNT(*) FROM eval_job_tasks WHERE job_id = ?", (job_id,)
        ).fetchone()[0]
    finally:
        conn.close()


def list_jobs(limit=20):
    conn = storage.get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM eval_jobs ORDER BY created_at DESC, id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()
    return [_job_from_row(row) for row in rows]


def recover_interrupted(message="进程重启导致任务中断"):
    """把重启前遗留的 queued / running 任务标记为失败，返回被中断的任务信息。"""
    conn = storage.get_conn()
    try:
        rows = conn.execute(
            "UPDATE eval_jobs SET status = 'failed', error = ?, finished_at = ? "
            "WHERE status IN ('queued', 'running') "
            "RETURNING id, request, attempt, error",
            (message, _now()),
        ).fetchall()
        conn.commit()
    finally:
        conn.close()
    return [_resume_info(row) for row in rows]


def reconcile_stale(stale_seconds, message=None):
    """回收心跳超时的 running 任务（worker 崩溃 / 进程被杀死），返回任务信息。"""
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(seconds=int(stale_seconds))).isoformat(timespec="seconds")
    message = message or f"worker 心跳超时（超过 {stale_seconds} 秒），任务已被回收"
    conn = storage.get_conn()
    try:
        rows = conn.execute(
            "UPDATE eval_jobs SET status = 'failed', error = ?, finished_at = ? "
            "WHERE status = 'running' "
            "  AND COALESCE(heartbeat_at, started_at, created_at) < ? "
            "RETURNING id, request, attempt, error",
            (message, now.isoformat(timespec="seconds"), cutoff),
        ).fetchall()
        conn.commit()
    finally:
        conn.close()
    return [_resume_info(row) for row in rows]


def trim(max_keep=50):
    """只保留最近 max_keep 个已结束任务，避免任务表无限增长。"""
    conn = storage.get_conn()
    try:
        conn.execute(
            "DELETE FROM eval_jobs WHERE status IN ('succeeded', 'failed') AND id NOT IN ("
            "  SELECT id FROM eval_jobs WHERE status IN ('succeeded', 'failed')"
            "  ORDER BY created_at DESC, id DESC LIMIT ?"
            ")",
            (int(max_keep),),
        )
        conn.execute(
            "DELETE FROM eval_job_tasks WHERE job_id NOT IN (SELECT id FROM eval_jobs)"
        )
        conn.commit()
    finally:
        conn.close()
