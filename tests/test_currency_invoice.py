"""多币种发票：外币按汇率折算成人民币后比较限额与预算。"""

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
        "invoice_no": "INV-FX001",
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


def test_foreign_invoice_is_converted_before_limit_check():
    result = evaluate(invoice(amount=200.0, exchange_rate=7.2))
    assert result["status"] == "approved"
    assert "1440.00" in result["summary"]


def test_foreign_invoice_over_limit_after_conversion():
    result = evaluate(invoice(amount=300.0, exchange_rate=7.2))
    assert result["status"] == "pending_approval"
    assert "over_limit" in result["risks"]
    assert "2160.00" in result["summary"]


def test_foreign_invoice_without_exchange_rate_is_need_info():
    result = evaluate(invoice(exchange_rate=None))
    assert result["status"] == "need_info"
    assert "currency_invalid" in result["risks"]
    assert "汇率" in result["summary"]


def test_cny_invoice_with_exchange_rate_is_need_info():
    result = evaluate(invoice(currency="CNY", exchange_rate=7.2))
    assert result["status"] == "need_info"
    assert "汇率" in result["summary"]


def test_invalid_exchange_rate_is_need_info():
    result = evaluate(invoice(amount=100.0, exchange_rate=0))
    assert result["status"] == "need_info"
    assert "汇率" in result["summary"]


def test_foreign_invoice_budget_insufficient_after_conversion():
    tight = dict(BUDGET)
    tight["remaining"] = 500.0
    result = evaluate(invoice(amount=100.0, exchange_rate=7.2), tight)
    assert result["status"] == "pending_approval"
    assert "budget_insufficient" in result["risks"]
    assert "720.00" in result["summary"]
