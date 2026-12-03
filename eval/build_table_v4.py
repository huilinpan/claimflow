"""生成 10 条「多币种」v4 用例（规则标签由 rules.evaluate 校验）。"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from claimflow import rules  # noqa: E402

BASE_BUDGET = {
    "found": True,
    "amount": 50000.0,
    "used": 12000.0,
    "frozen": 0.0,
    "remaining": 38000.0,
    "enough": True,
}

TASKS = []
counter = 0


def make(group, desc, amount, currency, rate, *, budget=None, status, decision, items=None):
    global counter
    counter += 1
    invoice = {
        "invoice_no": f"INV-FX{counter:04d}",
        "invoice_date": "2026-11-01",
        "seller": "某海外供应商",
        "amount": amount,
        "tax_no": "913100001234567890",
        "scenario": "normal",
        "currency": currency,
    }
    if rate is not None:
        invoice["exchange_rate"] = rate
    if items:
        invoice["items"] = items
    task = {
        "id": f"F{counter:02d}",
        "group": group,
        "desc": desc,
        "invoice": invoice,
        "reason": "采购海外软件授权",
        "project": "P001",
        "budget": dict(budget or BASE_BUDGET),
        "verify_error": None,
        "duplicate": None,
        "expect_status": status,
        "expect_decision": decision,
    }
    actual = rules.evaluate(
        task["invoice"], task["reason"], task["project"], task["budget"]
    )
    assert actual["status"] == status, (task["id"], actual)
    assert actual["decision"] == decision, (task["id"], actual)
    TASKS.append(task)


make("fx_approved", "USD 200 × 7.2 = 1440", 200.0, "USD", 7.2, status="approved", decision="auto_approve")
make("fx_approved", "EUR 100 × 7.8 = 780", 100.0, "EUR", 7.8, status="approved", decision="auto_approve")
make(
    "fx_approved",
    "USD 150 × 7.2 = 1080，带明细",
    150.0,
    "USD",
    7.2,
    status="approved",
    decision="auto_approve",
    items=[
        {"name": "License A", "quantity": 1, "unit_price": 100.0, "amount": 100.0},
        {"name": "Support", "quantity": 1, "unit_price": 50.0, "amount": 50.0},
    ],
)
make("fx_over_limit", "USD 300 × 7.2 = 2160 超限", 300.0, "USD", 7.2, status="pending_approval", decision="manual_review")
make("fx_over_limit", "EUR 260 × 7.8 = 2028 超限", 260.0, "EUR", 7.8, status="pending_approval", decision="manual_review")
tight = dict(BASE_BUDGET)
tight["remaining"] = 500.0
make("fx_budget", "USD 100 × 7.2 = 720 超预算", 100.0, "USD", 7.2, budget=tight, status="pending_approval", decision="manual_review")
make("fx_error", "USD 缺少汇率", 200.0, "USD", None, status="need_info", decision="ask_user")
make("fx_error", "CNY 却填了汇率", 200.0, "CNY", 7.2, status="need_info", decision="ask_user")
make("fx_error", "汇率为 0", 100.0, "USD", 0, status="need_info", decision="ask_user")
make("fx_error", "币种代码只有两位", 100.0, "US", 7.2, status="need_info", decision="ask_user")

assert len(TASKS) == 10
out = ROOT / "eval" / "tasks_table_v4.json"
out.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "tasks", len(TASKS))
