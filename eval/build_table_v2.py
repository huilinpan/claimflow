"""生成 10 条「折扣 + 表格发票」v2 用例（规则标签由 rules.evaluate 校验）。"""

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


def make(group, desc, items, amount, *, budget=None, status, decision):
    global counter
    counter += 1
    task = {
        "id": f"D{counter:02d}",
        "group": group,
        "desc": desc,
        "invoice": {
            "invoice_no": f"INV-D{counter:04d}",
            "invoice_date": "2026-11-01",
            "seller": "某办公用品有限公司",
            "amount": amount,
            "tax_no": "913100001234567890",
            "scenario": "normal",
            "items": items,
        },
        "reason": "采购办公用品与耗材",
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
    "discount_valid",
    "明细 1200 + 折扣 -100 = 1100",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
        {"name": "整单折扣", "discount": True, "amount": -100.0},
    ],
    1100.0,
    status="approved",
    decision="auto_approve",
)
make(
    "discount_valid",
    "两行 600+600，折扣 -50 = 1150",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 60.0, "amount": 600.0},
        {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
        {"name": "整单折扣", "discount": True, "amount": -50.0},
    ],
    1150.0,
    status="approved",
    decision="auto_approve",
)
make(
    "discount_valid",
    "kind=折扣 写法，-20 后 980",
    [
        {"name": "墨盒", "quantity": 2, "unit_price": 500.0, "amount": 1000.0},
        {"name": "折扣", "kind": "折扣", "amount": -20.0},
    ],
    980.0,
    status="approved",
    decision="auto_approve",
)
make(
    "discount_valid",
    "折扣 -0.01，1500 变 1499.99",
    [
        {"name": "办公桌", "quantity": 1, "unit_price": 1500.0, "amount": 1500.0},
        {"name": "分币优惠", "discount": True, "amount": -0.01},
    ],
    1499.99,
    status="approved",
    decision="auto_approve",
)
make(
    "discount_error",
    "折扣金额写成正数",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
        {"name": "整单折扣", "discount": True, "amount": 100.0},
    ],
    1300.0,
    status="need_info",
    decision="ask_user",
)
make(
    "discount_error",
    "折扣行缺少品名",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
        {"name": " ", "discount": True, "amount": -100.0},
    ],
    1100.0,
    status="need_info",
    decision="ask_user",
)
make(
    "discount_error",
    "折扣后合计 1100 与发票 1200 不一致",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
        {"name": "整单折扣", "discount": True, "amount": -100.0},
    ],
    1200.0,
    status="need_info",
    decision="ask_user",
)
make(
    "discount_over_limit",
    "折扣后仍超限 2400",
    [
        {"name": "办公桌", "quantity": 2, "unit_price": 1250.0, "amount": 2500.0},
        {"name": "整单折扣", "discount": True, "amount": -100.0},
    ],
    2400.0,
    status="pending_approval",
    decision="manual_review",
)
make(
    "discount_boundary",
    "折扣后刚好 2000，不超限",
    [
        {"name": "显示器", "quantity": 2, "unit_price": 1050.0, "amount": 2100.0},
        {"name": "整单折扣", "discount": True, "amount": -100.0},
    ],
    2000.0,
    status="approved",
    decision="auto_approve",
)
tight = dict(BASE_BUDGET)
tight["remaining"] = 1000.0
make(
    "discount_budget",
    "折扣后 1050，仍超预算 1000",
    [
        {"name": "显示器", "quantity": 1, "unit_price": 1100.0, "amount": 1100.0},
        {"name": "整单折扣", "discount": True, "amount": -50.0},
    ],
    1050.0,
    budget=tight,
    status="pending_approval",
    decision="manual_review",
)

assert len(TASKS) == 10
out = ROOT / "eval" / "tasks_table_v2.json"
out.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "tasks", len(TASKS))
