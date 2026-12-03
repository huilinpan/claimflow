"""生成 5 条多轮 API 用例，并用 runner 自检（HTTP/RBAC/审计）。"""

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from claimflow import multiturn_api  # noqa: E402


def invoice(no, amount=800.0, **overrides):
    data = {
        "invoice_no": no,
        "invoice_date": "2026-11-01",
        "seller": "上海某酒店",
        "amount": amount,
        "tax_no": "913100001234567890",
        "scenario": "normal",
    }
    data.update(overrides)
    return data


TASKS = [
    {
        "id": "API01",
        "group": "supplement",
        "desc": "缺发票号 → 补充后通过（审计含 claim.supplement）",
        "invoice": invoice(None, scenario="missing_field"),
        "reason": "客户现场支持，市内交通费",
        "project": "P001",
        "steps": [
            {"action": "submit", "expect": {"status": "need_info", "decision": "ask_user"}},
            {
                "action": "supplement",
                "payload": {"invoice_no": "API-INV-01"},
                "expect": {"status": "approved", "decision": "auto_approve"},
            },
        ],
        "expected_audit": ["claim.create", "claim.decide", "claim.supplement"],
    },
    {
        "id": "API02",
        "group": "return_then_supplement",
        "desc": "超限 → 经理退回 → 补金额后通过",
        "invoice": invoice("API-INV-02", amount=2500.0),
        "reason": "客户拜访住宿费",
        "project": "P001",
        "steps": [
            {"action": "submit", "expect": {"status": "pending_approval", "decision": "manual_review"}},
            {"action": "request_info", "expect": {"status": "need_info", "decision": "request_more_info"}},
            {
                "action": "supplement",
                "payload": {"amount": 1500.0},
                "expect": {"status": "approved", "decision": "auto_approve"},
            },
        ],
        "expected_audit": ["claim.create", "claim.decide", "claim.supplement"],
    },
    {
        "id": "API03",
        "group": "rbac",
        "desc": "非 need_info 补充 409 / 非本人补充 403",
        "invoice": invoice("API-INV-03", amount=2500.0),
        "reason": "客户拜访住宿费",
        "project": "P001",
        "steps": [
            {"action": "submit", "expect": {"status": "pending_approval", "decision": "manual_review"}},
            {
                "action": "supplement",
                "payload": {"invoice_no": "API-INV-03-X"},
                "expect": {"http": 409, "error_contains": "不可补充"},
            },
            {"action": "request_info", "expect": {"status": "need_info", "decision": "request_more_info"}},
            {
                "action": "supplement",
                "payload": {"invoice_no": "API-INV-03-Y"},
                "as": "manager",
                "expect": {"http": 403, "error_contains": "只能补充自己的报销单"},
            },
        ],
        "expected_audit": ["claim.create", "claim.decide"],
    },
    {
        "id": "API04",
        "group": "state_machine",
        "desc": "已自动通过的单再补充 → 409",
        "invoice": invoice("API-INV-04", amount=800.0),
        "reason": "客户现场支持，市内交通费",
        "project": "P001",
        "steps": [
            {"action": "submit", "expect": {"status": "approved", "decision": "auto_approve"}},
            {
                "action": "supplement",
                "payload": {"invoice_no": "API-INV-04-X"},
                "expect": {"http": 409, "error_contains": "不可补充材料"},
            },
        ],
    },
    {
        "id": "API05",
        "group": "approve",
        "desc": "超限 → 经理批准 → approved（审计含 claim.approve）",
        "invoice": invoice("API-INV-05", amount=2500.0),
        "reason": "客户拜访住宿费",
        "project": "P001",
        "steps": [
            {"action": "submit", "expect": {"status": "pending_approval", "decision": "manual_review"}},
            {
                "action": "approve",
                "decision": "approve",
                "comment": "客户拜访属实，同意报销",
                "expect": {"status": "approved", "decision": "human_approved"},
            },
        ],
        "expected_audit": ["claim.create", "claim.decide", "claim.approve"],
    },
]

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "tasks_multiturn_api.json"
    path.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
    report = multiturn_api.run_multiturn_api(
        tasks_path=str(path), report_name="tasks_multiturn_api.json", verbose=False
    )
    assert report["metrics"]["tasks_passed"] == len(TASKS), report

out = ROOT / "eval" / "tasks_multiturn_api.json"
out.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "tasks", len(TASKS))

