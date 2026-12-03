"""生成 20 条表格发票评测用例（规则标签由 rules.evaluate 校验）。

覆盖：正常明细、单张超限、行金额不一致、合计不一致、缺品名、预算不足。
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
import sys  # noqa: E402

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
        "id": f"TI{counter:02d}",
        "group": group,
        "desc": desc,
        "invoice": {
            "invoice_no": f"INV-TI{counter:04d}",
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


# 1-8 正常表格发票
make(
    "table_valid",
    "两张明细，金额合计等于发票总额",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 60.0, "amount": 600.0},
        {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
    ],
    1200.0,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "三张明细，含 0.5 元单价",
    [
        {"name": "签字笔", "quantity": 20, "unit_price": 2.5, "amount": 50.0},
        {"name": "文件夹", "quantity": 5, "unit_price": 12.0, "amount": 60.0},
        {"name": "订书机", "quantity": 1, "unit_price": 35.0, "amount": 35.0},
    ],
    145.0,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "单张明细，数量 1",
    [{"name": "移动硬盘", "quantity": 1, "unit_price": 480.0, "amount": 480.0}],
    480.0,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "四张明细，金额带分币",
    [
        {"name": "A4 纸", "quantity": 3, "unit_price": 22.5, "amount": 67.5},
        {"name": "美工刀", "quantity": 2, "unit_price": 8.9, "amount": 17.8},
        {"name": "胶带", "quantity": 4, "unit_price": 3.3, "amount": 13.2},
        {"name": "计算器", "quantity": 1, "unit_price": 45.0, "amount": 45.0},
    ],
    143.5,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "两张明细，总额接近但未超 2000",
    [
        {"name": "打印机", "quantity": 1, "unit_price": 1500.0, "amount": 1500.0},
        {"name": "硒鼓", "quantity": 1, "unit_price": 400.0, "amount": 400.0},
    ],
    1900.0,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "多行同品名合并",
    [
        {"name": "打印纸", "quantity": 5, "unit_price": 60.0, "amount": 300.0},
        {"name": "打印纸", "quantity": 5, "unit_price": 60.0, "amount": 300.0},
    ],
    600.0,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "数量为小数（重量）",
    [{"name": "墨粉", "quantity": 1.5, "unit_price": 200.0, "amount": 300.0}],
    300.0,
    status="approved",
    decision="auto_approve",
)
make(
    "table_valid",
    "小额明细，金额 28.5",
    [{"name": "回形针", "quantity": 3, "unit_price": 9.5, "amount": 28.5}],
    28.5,
    status="approved",
    decision="auto_approve",
)

# 9-12 正常明细但单张超限
make(
    "table_over_limit",
    "明细正确，总额 2400 超单张上限",
    [
        {"name": "办公桌", "quantity": 2, "unit_price": 900.0, "amount": 1800.0},
        {"name": "办公椅", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
    ],
    2400.0,
    status="pending_approval",
    decision="manual_review",
)
make(
    "table_over_limit",
    "单行 2600 超单张上限",
    [{"name": "服务器配件", "quantity": 1, "unit_price": 2600.0, "amount": 2600.0}],
    2600.0,
    status="pending_approval",
    decision="manual_review",
)
make(
    "table_over_limit",
    "明细正确，总额 2000.01 超限",
    [
        {"name": "显示器", "quantity": 2, "unit_price": 1000.0, "amount": 2000.0},
        {"name": "数据线", "quantity": 1, "unit_price": 0.01, "amount": 0.01},
    ],
    2000.01,
    status="pending_approval",
    decision="manual_review",
)
make(
    "table_over_limit",
    "明细正确，总额 3000",
    [{"name": "投影仪", "quantity": 1, "unit_price": 3000.0, "amount": 3000.0}],
    3000.0,
    status="pending_approval",
    decision="manual_review",
)

# 13-16 行金额与数量×单价不一致
make(
    "table_item_mismatch",
    "第一行 10×60 写成 650",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 60.0, "amount": 650.0},
        {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
    ],
    1250.0,
    status="need_info",
    decision="ask_user",
)
make(
    "table_item_mismatch",
    "单行数量 2 单价 100 写成 250",
    [{"name": "键盘", "quantity": 2, "unit_price": 100.0, "amount": 250.0}],
    250.0,
    status="need_info",
    decision="ask_user",
)
make(
    "table_item_mismatch",
    "单价小数位不一致",
    [{"name": "网线", "quantity": 3, "unit_price": 5.5, "amount": 17.0}],
    17.0,
    status="need_info",
    decision="ask_user",
)
make(
    "table_item_mismatch",
    "数量为 0 但金额不为 0",
    [{"name": "赠送鼠标", "quantity": 0, "unit_price": 50.0, "amount": 50.0}],
    50.0,
    status="need_info",
    decision="ask_user",
)

# 17-18 明细合计与发票金额不一致
make(
    "table_sum_mismatch",
    "明细合计 1100，发票 1200",
    [
        {"name": "打印纸", "quantity": 10, "unit_price": 50.0, "amount": 500.0},
        {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
    ],
    1200.0,
    status="need_info",
    decision="ask_user",
)
make(
    "table_sum_mismatch",
    "明细合计 480，发票 580",
    [{"name": "移动硬盘", "quantity": 1, "unit_price": 480.0, "amount": 480.0}],
    580.0,
    status="need_info",
    decision="ask_user",
)

# 19 缺品名
make(
    "table_item_missing_name",
    "明细行缺少品名",
    [{"name": " ", "quantity": 1, "unit_price": 1200.0, "amount": 1200.0}],
    1200.0,
    status="need_info",
    decision="ask_user",
)

# 20 明细正确但预算不足
tight = dict(BASE_BUDGET)
tight["remaining"] = 1000.0
make(
    "table_budget",
    "明细正确，预算只剩 1000",
    [
        {"name": "显示器", "quantity": 1, "unit_price": 900.0, "amount": 900.0},
        {"name": "键盘", "quantity": 1, "unit_price": 200.0, "amount": 200.0},
    ],
    1100.0,
    budget=tight,
    status="pending_approval",
    decision="manual_review",
)

assert len(TASKS) == 20
out = ROOT / "eval" / "tasks_table.json"
out.write_text(json.dumps(TASKS, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", out, "tasks", len(TASKS))


