"""项目配置：加载 .env，并决定使用 SQLite 还是 PostgreSQL。"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path=None):
    """读取项目根目录 .env；已存在的环境变量优先，不覆盖。"""
    env_path = Path(path) if path else ROOT / ".env"
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_dotenv()


def database_url():
    return os.environ.get("CLAIMFLOW_DATABASE_URL", "").strip()


def backend():
    url = database_url()
    if url.startswith(("postgres://", "postgresql://")):
        return "postgres"
    return "sqlite"


def queue_backend():
    """评测任务分发方式：inline（进程内线程池，默认）/ rq（Redis + RQ worker）。"""
    return (os.environ.get("CLAIMFLOW_QUEUE_BACKEND") or "inline").strip().lower()


def report_dir():
    """评测报告目录：默认 eval/reports。

    测试与 CI 用 CLAIMFLOW_REPORT_DIR 指到临时目录，避免用例把报告写进仓库；
    生产/本地不设该变量时行为与旧版完全一致。相对路径按项目根目录解析。
    """
    raw = os.environ.get("CLAIMFLOW_REPORT_DIR", "").strip()
    if not raw:
        return ROOT / "eval" / "reports"
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


def redis_url():
    return os.environ.get("CLAIMFLOW_REDIS_URL", "redis://127.0.0.1:6379/0")


def queue_name():
    return os.environ.get("CLAIMFLOW_QUEUE_NAME", "claimflow-eval")


def worker_metrics_port():
    """worker 独立指标端口；Prometheus 分别抓取 API 和 worker。"""
    return max(1, int(os.environ.get("CLAIMFLOW_WORKER_METRICS_PORT", "9101")))


def job_timeout():
    return int(os.environ.get("CLAIMFLOW_JOB_TIMEOUT", "3600"))


def job_heartbeat_seconds():
    return max(1, int(os.environ.get("CLAIMFLOW_JOB_HEARTBEAT_SECONDS", "10")))


def job_stale_seconds():
    return max(5, int(os.environ.get("CLAIMFLOW_JOB_STALE_SECONDS", "60")))


def job_heal_seconds():
    return max(5, int(os.environ.get("CLAIMFLOW_JOB_HEAL_SECONDS", "30")))


def job_max_attempts():
    return max(1, int(os.environ.get("CLAIMFLOW_JOB_MAX_ATTEMPTS", "2")))


def auto_resume():
    return os.environ.get("CLAIMFLOW_AUTO_RESUME", "1").strip().lower() not in ("0", "false", "off", "no")


def alert_queue_depth():
    """健康检查告警阈值：排队任务数超过该值标记 degraded。"""
    return max(1, int(os.environ.get("CLAIMFLOW_ALERT_QUEUE_DEPTH", "20")))


def alert_heartbeat_age_seconds():
    """健康检查告警阈值：running 任务心跳超过该秒数标记 degraded。"""
    return max(5, int(os.environ.get("CLAIMFLOW_ALERT_HEARTBEAT_AGE_SECONDS", "120")))


def login_max_attempts():
    return max(1, int(os.environ.get("CLAIMFLOW_LOGIN_MAX_ATTEMPTS", "5")))


def login_window_seconds():
    return max(10, int(os.environ.get("CLAIMFLOW_LOGIN_WINDOW_SECONDS", "300")))
