"""pytest 公共配置：每个用例使用独立的 SQLite 数据库和进程内队列。"""

import os
import shutil
import tempfile
from pathlib import Path

_TMP_DIR = Path(tempfile.mkdtemp(prefix="claimflow_tests_"))

# 必须在导入 api / claimflow 之前设置，避免读到本地 .env 的 PostgreSQL 配置。
os.environ["CLAIMFLOW_DB_PATH"] = str(_TMP_DIR / "test.db")
# 评测报告写到临时目录：用例不允许再往仓库 eval/reports 里写产物
os.environ["CLAIMFLOW_REPORT_DIR"] = str(_TMP_DIR / "reports")
os.environ["CLAIMFLOW_DATABASE_URL"] = "sqlite:"
os.environ["CLAIMFLOW_QUEUE_BACKEND"] = "inline"
os.environ["CLAIMFLOW_JWT_SECRET"] = "claimflow-test-secret"
os.environ["CLAIMFLOW_DEMO_PASSWORD"] = "demo123"
os.environ["CLAIMFLOW_AUTO_RESUME"] = "0"
os.environ["CLAIMFLOW_EMBEDDING_PROVIDER"] = "hash"
os.environ["CLAIMFLOW_JOB_HEAL_SECONDS"] = "3600"
os.environ["CLAIMFLOW_JOB_HEARTBEAT_SECONDS"] = "3600"
os.environ["LLM_PROVIDER"] = "mock"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import api  # noqa: E402
from claimflow import storage  # noqa: E402


@pytest.fixture()
def client():
    """每个用例重建数据库；启动时自动写入用户、预算、制度和 100 张发票。"""
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(storage.DB_PATH) + suffix)
        if path.exists():
            path.unlink()
    storage.init_db()
    api.LOGIN_LIMITER._failures.clear()
    with TestClient(api.app) as test_client:
        yield test_client
    api.LOGIN_LIMITER._failures.clear()


@pytest.fixture()
def login(client):
    def _login(user_id="u_mgr", password="demo123"):
        response = client.post("/auth/login", json={"user_id": user_id, "password": password})
        assert response.status_code == 200, response.text
        body = response.json()
        return {"Authorization": f"Bearer {body['access_token']}"}, body

    return _login


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_TMP_DIR, ignore_errors=True)
