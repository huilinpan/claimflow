"""表格发票明细校验：行金额、合计与发票金额必须对得上。"""

from __future__ import annotations

from claimflow import rules

BUDGET = {
    "found": True,
    "amount": 50000.0,
    "used": 12000.0,
    "frozen": 0.0,
    "remaining": 38000.0,
    "enough": True,
}


def invoice(**overrides):
    base = {
        "invoice_no": "INV-T001",
        "invoice_date": "2026-11-01",
        "seller": "某办公用品有限公司",
        "amount": 1200.0,
        "tax_no": "913100001234567890",
        "scenario": "normal",
    }
    base.update(overrides)
    return base


def evaluate(inv):
    return rules.evaluate(inv, "采购打印纸与耗材", "P001", BUDGET)


def test_valid_table_invoice_is_approved():
    result = evaluate(
        invoice(
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 60.0, "amount": 600.0},
                {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
            ]
        )
    )
    assert result["status"] == "approved"
    assert result["decision"] == "auto_approve"


def test_item_amount_must_match_quantity_times_price():
    result = evaluate(
        invoice(
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 60.0, "amount": 650.0},
                {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
            ]
        )
    )
    assert result["status"] == "need_info"
    assert result["decision"] == "ask_user"
    assert "invoice_items_mismatch" in result["risks"]


def test_items_total_must_match_invoice_amount():
    result = evaluate(
        invoice(
            amount=1200.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 50.0, "amount": 500.0},
                {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.0},
            ],
        )
    )
    assert result["status"] == "need_info"
    assert "明细合计" in result["summary"]


def test_item_without_name_is_asked_for_more_info():
    result = evaluate(
        invoice(
            items=[{"name": " ", "quantity": 1, "unit_price": 1200.0, "amount": 1200.0}]
        )
    )
    assert result["status"] == "need_info"
    assert "品名" in result["summary"]


def test_invoice_without_items_keeps_old_behaviour():
    result = evaluate(invoice())
    assert result["status"] == "approved"
    assert rules.validate_items(invoice()) is None


def test_items_total_allows_one_cent_rounding():
    result = evaluate(
        invoice(
            amount=1200.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 60.0, "amount": 600.0},
                {"name": "硒鼓", "quantity": 2, "unit_price": 300.0, "amount": 600.01},
            ],
        )
    )
    assert result["status"] == "approved"

def test_discount_row_is_allowed_and_subtracted_from_total():
    result = evaluate(
        invoice(
            amount=1100.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
                {"name": "整单折扣", "discount": True, "amount": -100.0},
            ],
        )
    )
    assert result["status"] == "approved"


def test_discount_amount_must_be_negative():
    result = evaluate(
        invoice(
            amount=1300.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
                {"name": "整单折扣", "discount": True, "amount": 100.0},
            ],
        )
    )
    assert result["status"] == "need_info"
    assert "折扣金额必须为负数" in result["summary"]


def test_negative_item_without_discount_flag_is_rejected():
    result = evaluate(
        invoice(
            amount=1100.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
                {"name": "来路不明的负数行", "quantity": 1, "unit_price": -100.0, "amount": -100.0},
            ],
        )
    )
    assert result["status"] == "need_info"
    assert "数量或金额不合法" in result["summary"]


def test_discount_row_still_needs_a_name():
    result = evaluate(
        invoice(
            amount=1100.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
                {"name": " ", "discount": True, "amount": -100.0},
            ],
        )
    )
    assert result["status"] == "need_info"
    assert "品名" in result["summary"]


def test_discount_row_participates_in_total_check():
    result = evaluate(
        invoice(
            amount=1200.0,
            items=[
                {"name": "打印纸", "quantity": 10, "unit_price": 120.0, "amount": 1200.0},
                {"name": "整单折扣", "discount": True, "amount": -100.0},
            ],
        )
    )
    assert result["status"] == "need_info"
    assert "明细合计" in result["summary"]

def test_tax_included_invoice_with_consistent_tax_is_approved():
    result = evaluate(
        invoice(
            amount=1000.0,
            items=[
                {
                    "name": "打印纸",
                    "quantity": 10,
                    "unit_price": 100.0,
                    "amount": 1000.0,
                    "tax_rate": 0.13,
                    "tax_amount": 115.04,
                }
            ]
        )
    )
    assert result["status"] == "approved"


def test_tax_included_invoice_with_wrong_tax_amount_is_need_info():
    result = evaluate(
        invoice(
            amount=1000.0,
            items=[
                {
                    "name": "打印纸",
                    "quantity": 10,
                    "unit_price": 100.0,
                    "amount": 1000.0,
                    "tax_rate": 0.13,
                    "tax_amount": 100.0,
                }
            ]
        )
    )
    assert result["status"] == "need_info"
    assert "税额" in result["summary"]


def test_tax_exclusive_invoice_totals_net_plus_tax():
    result = evaluate(
        invoice(
            amount=1130.0,
            tax_included=False,
            items=[
                {
                    "name": "打印纸",
                    "quantity": 10,
                    "unit_price": 100.0,
                    "amount": 1000.0,
                    "tax_rate": 0.13,
                    "tax_amount": 130.0,
                }
            ],
        )
    )
    assert result["status"] == "approved"


def test_tax_exclusive_invoice_missing_tax_in_total_is_need_info():
    result = evaluate(
        invoice(
            amount=1000.0,
            tax_included=False,
            items=[
                {
                    "name": "打印纸",
                    "quantity": 10,
                    "unit_price": 100.0,
                    "amount": 1000.0,
                    "tax_rate": 0.13,
                    "tax_amount": 130.0,
                }
            ],
        )
    )
    assert result["status"] == "need_info"
    assert "明细合计" in result["summary"]


def test_tax_amount_without_rate_is_need_info():
    result = evaluate(
        invoice(
            amount=1000.0,
            items=[
                {
                    "name": "打印纸",
                    "quantity": 10,
                    "unit_price": 100.0,
                    "amount": 1000.0,
                    "tax_amount": 130.0,
                }
            ]
        )
    )
    assert result["status"] == "need_info"
    assert "缺少税率" in result["summary"]


def test_tax_rate_out_of_range_is_need_info():
    result = evaluate(
        invoice(
            amount=1000.0,
            items=[
                {
                    "name": "打印纸",
                    "quantity": 10,
                    "unit_price": 100.0,
                    "amount": 1000.0,
                    "tax_rate": 1.3,
                }
            ]
        )
    )
    assert result["status"] == "need_info"
    assert "税率" in result["summary"]

