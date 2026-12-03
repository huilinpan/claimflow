"""金额归一化与发票文本标签解析测试。"""

from claimflow import extractor
from claimflow.llm import _parse_invoice_text
from claimflow.money import normalize_amount


def test_normalize_amount_common_formats():
    assert normalize_amount("¥1,200.00") == 1200.0
    assert normalize_amount("1,200.00") == 1200.0
    assert normalize_amount("2000.00元") == 2000.0
    assert normalize_amount("１２００.００") == 1200.0
    assert normalize_amount("1.2万元") == 12000.0
    assert normalize_amount("2000.00元（含税）") == 2000.0
    assert normalize_amount(1500.5) == 1500.5
    assert normalize_amount(None) is None
    assert normalize_amount("abc") is None


def test_normalize_amount_chinese_numerals():
    assert normalize_amount("贰仟元") == 2000.0
    assert normalize_amount("壹仟贰佰叁拾肆元伍角陆分") == 1234.56
    assert normalize_amount("壹万零伍元") == 10005.0
    assert normalize_amount("人民币贰仟元整") == 2000.0
    assert normalize_amount("伍角") == 0.5


def test_parse_invoice_text_labels_and_amount():
    text = "\n".join([
        "发票号码：ADV-100",
        "开票日期：2026-11-01",
        "销售方：上海某酒店",
        "价税合计：¥1,200.00",
        "纳税人识别号：913100001234567890",
    ])
    data = _parse_invoice_text(text)
    assert data["amount"] == 1200.0
    assert data["invoice_no"] == "ADV-100"
    assert data["seller"] == "上海某酒店"

    text = text.replace("价税合计", "金额（元）")
    assert _parse_invoice_text(text)["amount"] == 1200.0


def test_extractor_normalizes_amount():
    fields, missing, _ = extractor._normalize({
        "invoice_no": "ADV-101",
        "invoice_date": "2026-11-01",
        "seller": "上海某酒店",
        "amount": "贰仟元",
        "tax_no": "913100001234567890",
        "confidence": 0.9,
    })
    assert fields["amount"] == 2000.0
    assert missing == []
