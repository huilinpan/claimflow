"""工具契约回归：发票号缺失时的参数口径必须写进 prompt 与工具描述。

背景：2026-11-29 的 500 条真实模型复盘发现，30/2000 项参数核对失败全部发生在
「发票号缺失」用例——模型把缺失值传成空串（14 条）或发票 id（1 条），而评测口径
期望 null。按方案 C，只补契约与 prompt，不改指标口径；本测试防止契约被回退。
"""

from claimflow import evaluate, planner


def _tool_spec(name):
    return next(spec["function"] for spec in planner.TOOL_SPECS if spec["function"]["name"] == name)


def test_prompt_declares_missing_invoice_no_contract():
    prompt = planner.SYSTEM_PROMPT
    assert planner.PROMPT_VERSION == "v4.13.5"
    # 缺失时传 null，而不是空串 / 占位符 / 发票 id
    assert "invoice_no 传 JSON null" in prompt
    assert "不得传空字符串" in prompt
    assert "发票 id" in prompt
    # 工具返回 missing_invoice_no 属预期结果，按字段缺失处理
    assert "missing_invoice_no" in prompt
    assert "need_info / ask_user" in prompt


def test_prompt_requires_tax_no_and_budget_boundary():
    """v4.13.4：税号缺失与 0.01 元预算差都必须转人工，不得四舍五入。"""
    prompt = planner.SYSTEM_PROMPT
    assert "税号（tax_no）" in prompt
    assert "税号缺失一律按“需要补充材料 / ask_user”处理" in prompt
    assert "少 0.01 元也算不足" in prompt
    assert "不得四舍五入" in prompt


def test_tool_specs_describe_missing_invoice_no():
    for name in ("verify_invoice", "check_duplicate"):
        spec = _tool_spec(name)
        assert "null" in spec["description"]
        assert "缺失" in spec["description"]
        assert "null" in spec["parameters"]["properties"]["invoice_no"]["description"]
        # 保持 required：避免模型在号码存在时直接省略参数
        assert "invoice_no" in spec["parameters"]["required"]


def test_missing_invoice_no_argument_semantics():
    """指标口径未改：缺失场景下 null 才算对，空串与占位符仍记偏差。"""
    task = {"project": "P001", "invoice": {"invoice_no": None, "amount": 450.0}}

    def checks(args):
        transcript = [
            {"tool": "extract_invoice", "args": {"raw_text": "发票号码：（缺失）"}},
            {"tool": "verify_invoice", "args": args},
            {"tool": "check_duplicate", "args": args},
        ]
        return {item["tool"]: item for item in evaluate._tool_checks(task, transcript)}

    assert checks({"invoice_no": None})["verify_invoice"]["ok"] is True
    assert checks({"invoice_no": None})["check_duplicate"]["ok"] is True
    # 省略参数等同于 None，也算通过
    assert checks({})["verify_invoice"]["ok"] is True
    # 空串与占位符仍然失败，说明本次没有放松指标
    assert checks({"invoice_no": ""})["verify_invoice"]["ok"] is False
    assert checks({"invoice_no": "I_missing"})["check_duplicate"]["ok"] is False


def test_prompt_keeps_required_tools():
    assert planner.REQUIRED_TOOLS == [
        "extract_invoice",
        "verify_invoice",
        "check_duplicate",
        "query_budget",
    ]
    assert "必须实际调用 extract_invoice、verify_invoice、check_duplicate、query_budget" in planner.SYSTEM_PROMPT

def test_prompt_treats_missing_budget_remaining_as_insufficient():
    """ADV-067：预算剩余为 null（无法计算）也必须转人工，不得自动通过。"""
    prompt = planner.SYSTEM_PROMPT
    assert "剩余额度缺失（null）" in prompt
    assert "剩余额度为 null / 缺失也算不足" in prompt
