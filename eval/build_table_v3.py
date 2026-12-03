"""生成 10 条「行级税率」v3 用例（规则标签由 rules.evaluate 校验）。"""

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


def make(group, desc, items, amount, *, tax_included=None, status, decision):
    global counter
    counter += 1
    invoice = {
        "invoice_no": f"INV-TX{counter:04d}",
        "invoice_date": "2026-11-01",
        "seller": "某办公用品有限公司",
        "amount": amount,
        "tax_no": "913100001234567890",
        "scenario": "normal",
        "items": items,
    }
    if tax_included is not None:
        invoice["tax_included"] = tax_included
    task = {
        "id": f"T{counter:02d}",
        "group": group,
        "desc": desc,
        "invoice": invoice,
        "reason": "采购办公用品与耗材",
        "project": "P001",
        "budget": dict(BASE_BUDGET),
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


# 含税价（tax_included 默认 true）
make(
    "tax_included",
    "单行含税 1000，13% 税额 115.04",
    [{"name": "打印纸", "quantity": 10, "unit_price": 100.0, "amount": 1000.0, "tax_rate": 0.13, "tax_amount": 115.04}],
    1000.0,
    status="approved",
    decision="auto_approve",
)
make(
    "tax_included",
    "两行 6% + 13% 含税合计 1000",
    [
        {"name": "复印纸", "quantity": 60, "unit_price": 10.0, "amount": 600.0, "tax_rate": 0.06, "tax_amount": 33.96},
        {"name": "硒鼓", "quantity": 4, "unit_price": 100.0, "amount": 400.0, "tax_rate": 0.13, "tax_amount": 46.02},
    ],
    1000.0,
    status="approved",
    decision="auto_approve",
)
make(
    "tax_included",
    "含税 99.99，税额按分币四舍五入",
    [{"name": "墨盒", "quantity": 1, "unit_price": 99.99, "amount": 99.99, "tax_rate": 0.13, "tax_amount": 11.50}],
    99.99,
    status="approved",
    decision="auto_approve",
)
make(
    "tax_included",
    "一行含税 500 + 一行无税率 300",
    [
        {"name": "打印纸", "quantity": 5, "unit_price": 100.0, "amount": 500.0, "tax_rate": 0.06, "tax_amount": 28.30},
        {"name": "文件夹", "quantity": 10, "unit_price": 30.0, "amount": 300.0},
    ],
    800.0,
    status="approved",
    decision="auto_approve",
)
# 不含税价
make(
    "tax_exclusive",
    "不含税 1000 + 13% 税 = 1130",
    [{"name": "打印纸", "quantity": 10, "unit_price": 100.0, "amount": 1000.0, "tax_rate": 0.13, "tax_amount": 130.0}],
    1130.0,
    tax_included=False,
    status="approved",
    decision="auto_approve",
)
make(
    "tax_exclusive",
    "两行不含税 500×6% + 700×13% = 1321",
    [
        {"name": "复印纸", "quantity": 5, "unit_price": 100.0, "amount": 500.0, "tax_rate": 0.06, "tax_amount": 30.0},
        {"name": "硒鼓", "quantity": 7, "unit_price": 100.0, "amount": 700.0, "tax_rate": 0.13, "tax_amount": 91.0},
    ],
    1321.0,
    tax_included=False,
    status="approved",
    decision="auto_approve",
)
make(
    "tax_exclusive",
    "不含税 1000，只给税率不给税额，自动算 130",
    [{"name": "打印纸", "quantity": 10, "unit_price": 100.0, "amount": 1000.0, "tax_rate": 0.13}],
    1130.0,
    tax_included=False,
    status="approved",
    decision="auto_approve",
)
# 错误
make(
    "tax_error",
    "含税发票税额写成 100（应为 115.04）",
    [{"name": "打印纸", "quantity": 10, "unit_price": 100.0, "amount": 1000.0, "tax_rate": 0.13, "tax_amount": 100.0}],
    1000.0,
    status="need_info",
    decision="ask_user",
)
make(
    "tax_error",
    "不含税发票总额漏掉税额（1000 应为 1130）",
    [{"name": "打印纸", "quantity": 10, "unit_price": 100.0, "amount": 1000.0, "tax_rate": 0.13, "tax_amount": 130.0}],
    1000.0,
    tax_included=False,
    status="need_info",
    decision="ask_user",
)
make(
    "tax_error",
    "税率 1.3 超出 0–1",
    [{"name": "打印纸", "quantity": 10, "unit_price": 100.0, "amount": 1000.0, "tax_rate": 1.3}],
    1000.0,
    status="need_info",
    decision="ask_user",
)

assert len(TASKS) == 10
out = ROOT / "eval" / "tasks_table_v3.json"
out.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "tasks", len(TASKS))
