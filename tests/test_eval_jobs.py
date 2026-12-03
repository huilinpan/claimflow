"""异步评测任务：inline 执行、权限、取消和失败重试。"""

import time

from claimflow import evaluate, taskqueue


def wait_for_job(client, headers, job_id, timeout=20.0):
    deadline = time.time() + timeout
    job = None
    while time.time() < deadline:
        job = client.get(f"/eval/jobs/{job_id}", headers=headers).json()["job"]
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.2)
    return job


def test_eval_runs_inline(client, login):
    headers, _ = login("u_mgr")
    response = client.post(
        "/eval/run",
        headers=headers,
        json={"mode": "rules", "limit": 2, "task_set": "v1"},
    )
    assert response.status_code == 202
    job = response.json()["job"]
    assert job["request"]["trace_id"]

    final = wait_for_job(client, headers, job["id"])
    assert final["status"] == "succeeded", final.get("error")
    assert final["summary"]["accuracy"] == 100.0

    listed = client.get("/eval/jobs", headers=headers).json()
    assert any(item["id"] == job["id"] for item in listed["items"])


def test_eval_requires_manager(client, login):
    headers, _ = login("u_emp")
    response = client.post(
        "/eval/run",
        headers=headers,
        json={"mode": "rules", "limit": 1, "task_set": "v1"},
    )
    assert response.status_code == 403


def test_cancel_queued_job(client, login, monkeypatch):
    monkeypatch.setattr(taskqueue, "dispatch", lambda job_id, payload: None)
    headers, _ = login("u_mgr")
    job = client.post(
        "/eval/run",
        headers=headers,
        json={"mode": "rules", "limit": 1, "task_set": "v1"},
    ).json()["job"]
    assert job["status"] == "queued"

    cancelled = client.post(f"/eval/jobs/{job['id']}/cancel", headers=headers)
    assert cancelled.status_code == 200
    assert cancelled.json()["job"]["status"] == "cancelled"


def test_failed_job_can_retry(client, login, monkeypatch):
    headers, _ = login("u_mgr")
    original = evaluate.run_eval

    def boom(**kwargs):
        raise RuntimeError("forced failure")

    monkeypatch.setattr(evaluate, "run_eval", boom)
    job = client.post(
        "/eval/run",
        headers=headers,
        json={"mode": "rules", "limit": 1, "task_set": "v1"},
    ).json()["job"]
    failed = wait_for_job(client, headers, job["id"])
    assert failed["status"] == "failed"
    assert "forced failure" in failed["error"]

    monkeypatch.setattr(evaluate, "run_eval", original)
    retried = client.post(f"/eval/jobs/{job['id']}/retry", headers=headers)
    assert retried.status_code == 202
    final = wait_for_job(client, headers, retried.json()["job"]["id"])
    assert final["status"] == "succeeded"
