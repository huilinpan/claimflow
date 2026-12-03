"""多轮 API 层评测：HTTP 状态码、RBAC 与审计序列。"""

from __future__ import annotations

import json
from pathlib import Path

from claimflow import config, multiturn_api

ROOT = Path(__file__).resolve().parents[1]


def test_multiturn_api_pipeline_passes():
    report = multiturn_api.run_multiturn_api(
        tasks_path="eval/tasks_multiturn_api.json",
        report_name="multiturn_api_test.json",
        verbose=False,
    )
    assert report["metrics"]["tasks"] == 5
    assert report["metrics"]["tasks_passed"] == 5
    assert report["schema"] == "multiturn-api-v1"
    out = config.report_dir() / "multiturn_api_test.json"
    assert json.loads(out.read_text(encoding="utf-8"))["metrics"] == report["metrics"]


def test_multiturn_api_records_http_codes_and_audit():
    report = multiturn_api.run_multiturn_api(
        tasks_path="eval/tasks_multiturn_api.json",
        report_name="multiturn_api_audit.json",
        verbose=False,
    )
    tasks = {item["id"]: item for item in report["per_task"]}

    rbac = tasks["API03"]
    assert [step["http"] for step in rbac["steps"]] == [201, 409, 200, 403]
    assert "claim.supplement" not in rbac["audit_actions"]
    assert "claim.request_info" in rbac["audit_actions"]

    approved = tasks["API05"]
    assert approved["final_status"] == "approved"
    assert "claim.approve" in approved["audit_actions"]
    assert tasks["API01"]["steps"][1]["actual"]["status"] == "approved"
