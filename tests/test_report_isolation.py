"""评测报告目录隔离：用例和异步任务不得再往仓库 eval/reports 写产物。

背景：v4.13.1 之前报告目录硬编码为 storage.ROOT/eval/reports，
跑一次 pytest 就会往仓库塞 api_J*.json（2026-11-29 交接时已积累 95 个），
污染交付目录、也让每次评测的 diff 不可读。
"""

import json
import time

from claimflow import config, evaluate, storage


def _repo_report_names():
    path = storage.ROOT / "eval" / "reports"
    return sorted(item.name for item in path.iterdir() if item.is_file())


def _wait_job(client, headers, job_id, timeout=20.0):
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = client.get(f"/eval/jobs/{job_id}", headers=headers).json()["job"]
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.1)
    return job


def test_report_dir_defaults_to_repo(monkeypatch):
    monkeypatch.delenv("CLAIMFLOW_REPORT_DIR", raising=False)
    assert config.report_dir() == storage.ROOT / "eval" / "reports"


def test_report_dir_follows_env(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAIMFLOW_REPORT_DIR", str(tmp_path / "reports"))
    assert config.report_dir() == tmp_path / "reports"
    # 相对路径按项目根目录解析，避免受启动目录影响
    monkeypatch.setenv("CLAIMFLOW_REPORT_DIR", "tmp/reports")
    assert config.report_dir() == storage.ROOT / "tmp" / "reports"


def test_rules_report_stays_out_of_repo(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAIMFLOW_REPORT_DIR", str(tmp_path / "reports"))
    before = _repo_report_names()
    report = evaluate.run_eval(
        mode="rules",
        tasks_path="eval/tasks.json",
        report_name="isolation_rules.json",
        verbose=False,
    )
    assert report["total"] == 22
    written = tmp_path / "reports" / "isolation_rules.json"
    assert json.loads(written.read_text(encoding="utf-8"))["total"] == 22
    assert _repo_report_names() == before


def test_llm_report_stays_out_of_repo(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAIMFLOW_REPORT_DIR", str(tmp_path / "reports"))
    before = _repo_report_names()
    # 不给 report_name 时会写 llm_<时间戳>.json + latest.json，同样只能落临时目录
    evaluate.run_eval(mode="llm", provider="mock", tasks_path="eval/tasks.json", limit=1, verbose=False)
    assert (tmp_path / "reports" / "latest.json").exists()
    assert _repo_report_names() == before


def test_eval_job_report_path_follows_env(client, login, monkeypatch, tmp_path):
    reports = tmp_path / "reports"
    monkeypatch.setenv("CLAIMFLOW_REPORT_DIR", str(reports))
    headers, _ = login("u_mgr")
    job = client.post(
        "/eval/run",
        headers=headers,
        json={"mode": "rules", "limit": 2, "task_set": "v1"},
    ).json()["job"]

    final = _wait_job(client, headers, job["id"])
    assert final["status"] == "succeeded", final.get("error")
    assert final["report_path"].startswith(str(reports))
    assert (reports / f"api_{job['id']}.json").exists()
