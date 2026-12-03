"""生成 10 条「外币 + 含税/折扣」v5 用例（规则标签由 rules.evaluate 校验）。"""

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


def make(group, desc, amount, currency, rate, *, items=None, tax_included=None, budget=None, status, decision):
    global counter
    counter += 1
    invoice = {
        "invoice_no": f"INV-FX5{counter:04d}",
        "invoice_date": "2026-11-01",
        "seller": "某海外供应商",
        "amount": amount,
        "tax_no": "913100001234567890",
        "scenario": "normal",
        "currency": currency,
        "exchange_rate": rate,
    }
    if items:
        invoice["items"] = items
    if tax_included is not None:
        invoice["tax_included"] = tax_included
    task = {
        "id": f"V{counter:02d}",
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


make(
    "fx_tax_included",
    "USD 200 含税 13%，税额 23.01",
    200.0,
    "USD",
    7.2,
    items=[{"name": "License", "quantity": 1, "unit_price": 200.0, "amount": 200.0, "tax_rate": 0.13, "tax_amount": 23.01}],
    status="approved",
    decision="auto_approve",
)
make(
    "fx_tax_included",
    "EUR 100 含税 6%，税额 5.66",
    100.0,
    "EUR",
    7.8,
    items=[{"name": "Support", "quantity": 1, "unit_price": 100.0, "amount": 100.0, "tax_rate": 0.06, "tax_amount": 5.66}],
    status="approved",
    decision="auto_approve",
)
make(
    "fx_tax_exclusive",
    "USD 不含税 200 + 13% 税 26 = 226",
    226.0,
    "USD",
    7.2,
    tax_included=False,
    items=[{"name": "License", "quantity": 1, "unit_price": 200.0, "amount": 200.0, "tax_rate": 0.13, "tax_amount": 26.0}],
    status="approved",
    decision="auto_approve",
)
make(
    "fx_tax_exclusive",
    "EUR 不含税 100 + 6% 税 6 = 106",
    106.0,
    "EUR",
    7.8,
    tax_included=False,
    items=[{"name": "Support", "quantity": 1, "unit_price": 100.0, "amount": 100.0, "tax_rate": 0.06, "tax_amount": 6.0}],
    status="approved",
    decision="auto_approve",
)
make(
    "fx_discount",
    "USD 300 - 折扣 50 = 250",
    250.0,
    "USD",
    7.2,
    items=[
        {"name": "License", "quantity": 1, "unit_price": 300.0, "amount": 300.0},
        {"name": "Discount", "discount": True, "amount": -50.0},
    ],
    status="approved",
    decision="auto_approve",
)
make(
    "fx_discount_over_limit",
    "EUR 400 - 折扣 100 = 300，折算 2340 超限",
    300.0,
    "EUR",
    7.8,
    items=[
        {"name": "License", "quantity": 1, "unit_price": 400.0, "amount": 400.0},
        {"name": "Discount", "discount": True, "amount": -100.0},
    ],
    status="pending_approval",
    decision="manual_review",
)
make(
    "fx_tax_over_limit",
    "USD 不含税 300 + 13% 税 39 = 339，折算 2440.80 超限",
    339.0,
    "USD",
    7.2,
    tax_included=False,
    items=[{"name": "License", "quantity": 1, "unit_price": 300.0, "amount": 300.0, "tax_rate": 0.13, "tax_amount": 39.0}],
    status="pending_approval",
    decision="manual_review",
)
make(
    "fx_tax_error",
    "USD 含税 200，税额写成 100",
    200.0,
    "USD",
    7.2,
    items=[{"name": "License", "quantity": 1, "unit_price": 200.0, "amount": 200.0, "tax_rate": 0.13, "tax_amount": 100.0}],
    status="need_info",
    decision="ask_user",
)
tight = dict(BASE_BUDGET)
tight["remaining"] = 500.0
make(
    "fx_budget",
    "USD 不含税 100 + 13% 税 13 = 113，折算 813.60 超预算",
    113.0,
    "USD",
    7.2,
    tax_included=False,
    items=[{"name": "License", "quantity": 1, "unit_price": 100.0, "amount": 100.0, "tax_rate": 0.13, "tax_amount": 13.0}],
    budget=tight,
    status="pending_approval",
    decision="manual_review",
)
make(
    "fx_tax_error",
    "USD 含税，税率 1.3 越界",
    200.0,
    "USD",
    7.2,
    items=[{"name": "License", "quantity": 1, "unit_price": 200.0, "amount": 200.0, "tax_rate": 1.3}],
    status="need_info",
    decision="ask_user",
)

assert len(TASKS) == 10
out = ROOT / "eval" / "tasks_table_v5.json"
out.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "tasks", len(TASKS))
