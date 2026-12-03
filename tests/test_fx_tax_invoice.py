"""外币 + 含税/折扣组合：先按币种折算，再校验税与折扣。"""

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
        "invoice_no": "INV-FX-TAX-001",
        "invoice_date": "2026-11-01",
        "seller": "某海外供应商",
        "amount": 200.0,
        "tax_no": "913100001234567890",
        "scenario": "normal",
        "currency": "USD",
        "exchange_rate": 7.2,
    }
    base.update(overrides)
    return base


def evaluate(inv, budget=None):
    return rules.evaluate(inv, "采购海外软件授权", "P001", budget or BUDGET)


def test_foreign_tax_included_is_approved():
    result = evaluate(
        invoice(
            items=[
                {
                    "name": "License",
                    "quantity": 1,
                    "unit_price": 200.0,
                    "amount": 200.0,
                    "tax_rate": 0.13,
                    "tax_amount": 23.01,
                }
            ]
        )
    )
    assert result["status"] == "approved"
    assert "1440.00" in result["summary"]


def test_foreign_tax_exclusive_totals_net_plus_tax():
    result = evaluate(
        invoice(
            amount=226.0,
            tax_included=False,
            items=[
                {
                    "name": "License",
                    "quantity": 1,
                    "unit_price": 200.0,
                    "amount": 200.0,
                    "tax_rate": 0.13,
                    "tax_amount": 26.0,
                }
            ],
        )
    )
    assert result["status"] == "approved"
    assert "1627.20" in result["summary"]


def test_foreign_discount_is_applied_before_conversion():
    result = evaluate(
        invoice(
            amount=250.0,
            items=[
                {"name": "License", "quantity": 1, "unit_price": 300.0, "amount": 300.0},
                {"name": "Discount", "discount": True, "amount": -50.0},
            ],
        )
    )
    assert result["status"] == "approved"
    assert "1800.00" in result["summary"]


def test_foreign_tax_exclusive_over_limit_after_conversion():
    result = evaluate(
        invoice(
            amount=339.0,
            tax_included=False,
            items=[
                {
                    "name": "License",
                    "quantity": 1,
                    "unit_price": 300.0,
                    "amount": 300.0,
                    "tax_rate": 0.13,
                    "tax_amount": 39.0,
                }
            ],
        )
    )
    assert result["status"] == "pending_approval"
    assert "over_limit" in result["risks"]
    assert "2440.80" in result["summary"]


def test_foreign_tax_error_is_need_info():
    result = evaluate(
        invoice(
            items=[
                {
                    "name": "License",
                    "quantity": 1,
                    "unit_price": 200.0,
                    "amount": 200.0,
                    "tax_rate": 0.13,
                    "tax_amount": 100.0,
                }
            ]
        )
    )
    assert result["status"] == "need_info"
    assert "invoice_items_mismatch" in result["risks"]
