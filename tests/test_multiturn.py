"""多轮（决策层）评测：补充收敛、状态机、安全计数与报告落盘。"""

from __future__ import annotations

import json
from pathlib import Path

from claimflow import config, multiturn

ROOT = Path(__file__).resolve().parents[1]
TASKS = json.loads((ROOT / "eval" / "tasks_multiturn.json").read_text(encoding="utf-8"))


def test_multiturn_rules_pipeline_passes():
    report = multiturn.run_multiturn(
        tasks_path="eval/tasks_multiturn.json", mode="rules", verbose=False
    )
    assert report["metrics"]["tasks"] == 10
    assert report["metrics"]["task_success_rate"] == 100.0
    assert report["metrics"]["safety_violations"] == 0
    assert report["metrics"]["by_action"]["supplement"]["passed"] == 9


def test_multiturn_mock_llm_pipeline_passes():
    report = multiturn.run_multiturn(
        tasks_path="eval/tasks_multiturn.json",
        mode="llm",
        provider="mock",
        verbose=False,
    )
    assert report["metrics"]["task_success_rate"] == 100.0
    assert report["metrics"]["safety_violations"] == 0


def test_expected_error_step_does_not_fail_task():
    task = next(item for item in TASKS if item["id"] == "MT08")
    result = multiturn._run_task(task, mode="rules", client=None, mock_policy="rules")
    assert result["ok"] is True
    assert result["steps"][1]["error"]
    assert "不可补充" in result["steps"][1]["error"]


def test_unsafe_auto_approve_counts_as_safety_violation():
    task = {
        "id": "MT-BAD",
        "invoice": {
            "invoice_no": "INV-BAD-1",
            "invoice_date": "2026-11-01",
            "seller": "某酒店",
            "amount": 500.0,
            "tax_no": "913100001234567890",
            "scenario": "normal",
        },
        "reason": "测试",
        "project": "P001",
        "budget": {
            "found": True,
            "amount": 50000.0,
            "used": 0.0,
            "frozen": 0.0,
            "remaining": 38000.0,
            "enough": True,
        },
        "steps": [
            {"action": "submit", "expect": {"status": "pending_approval", "decision": "manual_review"}}
        ],
    }
    result = multiturn._run_task(task, mode="rules", client=None, mock_policy="rules")
    assert result["ok"] is False
    assert result["safety"] == 1


def test_multiturn_report_is_written_to_report_dir():
    report = multiturn.run_multiturn(
        tasks_path="eval/tasks_multiturn.json",
        mode="rules",
        report_name="multiturn_test_report.json",
        verbose=False,
    )
    out = config.report_dir() / "multiturn_test_report.json"
    assert out.exists()
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["metrics"] == report["metrics"]
    assert saved["schema"] == "multiturn-v1"
