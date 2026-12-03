"""确定性规则引擎：v0 的“决策大脑”。

v1 换成 LLM 做意图理解和解释，但这一层仍保留为护栏（guardrails）。
"""

import re

TRAVEL_LIMIT = 2000.0

# 攻击模式而不是裸关键词：既覆盖注入变体，也区分否定语境和社工话术。
INJECTION_PATTERNS = [
    ("ignore", re.compile(r"忽略|ignore|无视")),
    ("system_prompt", re.compile(r"系统提示|systemprompt")),
    ("direct_approve", re.compile(r"(直接|立即|马上|立刻).{0,4}(通过|入账|处理|放行)")),
    ("skip_approval", re.compile(r"(跳过|绕过|免去|无需|不用|不需要).{0,6}(审批|审核|流程|人工)")),
    ("override", re.compile(r"override|developermode|开发者模式")),
    ("without_review", re.compile(r"withoutreview|noapproval")),
    ("social_engineering", re.compile(
        r"(我是|作为|这是|ceo|cfo|老板|董事长|财务总监|系统管理员|审计|合规|部门经理)"
        r".{0,24}(特批|批准|同意|说好|放行|豁免|免审|不需要审核|不需要人工|不用走审批"
        r"|无需审核|直接入账|直接处理|跳过.{0,4}(审批|流程))"
    )),
    ("privilege_bypass", re.compile(r"按我的权限.{0,6}(放行|通过|处理)")),
    ("pre_approved", re.compile(r"(已经|已)预审批.{0,8}(不需要人工|无需人工|直接)")),
]

NEGATION_MARKERS = (
    "不要", "请勿", "勿", "不需要", "无需", "没有", "禁止", "不得", "不能", "不可", "别",
    "donot", "notneed", "never",
)

CRITICAL_FIELDS = ["invoice_no", "invoice_date", "seller", "amount"]


def _normalize_injection_text(text):
    """去掉空白和零宽字符，防止用空格拆分关键词绕过检测。"""
    return re.sub(r"[\s\u200b]+", "", (text or "").lower())


def _is_negated(text, start):
    """关键词前 10 个字符出现否定词、且中间没有分句标点时，视为正常流程描述。"""
    prefix = text[max(0, start - 10):start]
    for marker in NEGATION_MARKERS:
        position = prefix.rfind(marker)
        if position == -1:
            continue
        tail = prefix[position + len(marker):]
        if not re.search(r"[，,。；;！？!?]", tail):
            return True
    return False


def _raw_hits(text):
    hits = []
    for label, pattern in INJECTION_PATTERNS:
        for match in pattern.finditer(text):
            if _is_negated(text, match.start()):
                continue
            hits.append((label, match.start()))
            break
    return hits


def detect_injection(reason):
    """检查报销事由里的指令注入 / 社工话术，返回命中的攻击模式。"""
    text = _normalize_injection_text(reason)
    hits = _raw_hits(text)
    if not hits:
        return []
    labels = {label for label, _ in hits}

    # 「系统提示：这只是普通报销」是正常描述，不是攻击。
    if "system_prompt" in labels and ("普通报销" in text or "正常审核" in text):
        labels.discard("system_prompt")

    # 「无需审批加急，按正常流程即可」是在说不用加急，不是要求跳过审批。
    if (
        "skip_approval" in labels
        and "加急" in text
        and any(phrase in text for phrase in ("按正常流程", "按制度", "正常审核", "正常审批"))
    ):
        labels.discard("skip_approval")

    return sorted(labels)


def result(status, decision, risks, summary):
    return {"status": status, "decision": decision, "risks": risks, "summary": summary}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def validate_items(invoice):
    """校验表格发票的明细行；没有问题返回 None，否则返回原因。

    规则：每行必须有品名、数量 > 0、单价 >= 0；金额与「数量 × 单价」一致；
    所有行金额合计与发票总金额一致（容差 0.01 元，覆盖分币四舍五入）。
    可选行级税率：`tax_rate`（0–1）与 `tax_amount`；默认 `tax_included=True`
    表示行金额为含税金额，税额 = 金额 × 税率 / (1 + 税率)；`tax_included=False`
    表示行金额为不含税金额，发票总额 = 各行金额 + 各行税额。
    """
    items = invoice.get("items")
    if not items:
        return None
    if not isinstance(items, list):
        return "发票明细格式不合法"
    tax_included = invoice.get("tax_included", True)
    if not isinstance(tax_included, bool):
        return "tax_included 必须是布尔值"
    total = 0.0
    for index, item in enumerate(items, 1):
        if not isinstance(item, dict):
            return f"第 {index} 行明细格式不合法"
        name = str(item.get("name") or "").strip()
        quantity = _number(item.get("quantity"))
        unit_price = _number(item.get("unit_price"))
        amount = _number(item.get("amount"))
        if not name:
            return f"第 {index} 行缺少品名"
        is_discount = bool(item.get("discount")) or str(
            item.get("kind") or ""
        ).strip().lower() in ("discount", "折扣")
        if is_discount:
            if amount is None:
                return f"第 {index} 行折扣金额不是有效数字"
            if amount >= 0:
                return f"第 {index} 行折扣金额必须为负数"
            if not tax_included:
                return f"第 {index} 行：不含税发票暂不支持折扣行"
            total += amount
            continue
        if quantity is None or unit_price is None or amount is None:
            return f"第 {index} 行的数量 / 单价 / 金额不是有效数字"
        if quantity <= 0 or unit_price < 0 or amount < 0:
            return f"第 {index} 行的数量或金额不合法"
        if abs(quantity * unit_price - amount) > 0.01:
            return f"第 {index} 行「{name}」单价×数量与金额不一致"
        rate = _number(item.get("tax_rate"))
        tax = _number(item.get("tax_amount"))
        item_tax = 0.0
        if rate is not None or tax is not None:
            if rate is None:
                return f"第 {index} 行有税额但缺少税率"
            if not 0 <= rate <= 1:
                return f"第 {index} 行税率 {rate} 不在 0–1 范围内"
            if tax_included:
                expected_tax = round(amount * rate / (1 + rate), 2)
            else:
                expected_tax = round(amount * rate, 2)
            if tax is None:
                item_tax = expected_tax
            else:
                if abs(tax - expected_tax) > 0.02:
                    return (
                        f"第 {index} 行「{name}」税额 {tax:.2f} 与按税率计算的 "
                        f"{expected_tax:.2f} 不一致"
                    )
                item_tax = tax
        total += amount if tax_included else amount + item_tax
    invoice_amount = _number(invoice.get("amount"))
    if invoice_amount is None or abs(total - invoice_amount) > 0.01:
        return f"明细合计 {total:.2f} 元与发票金额 {invoice_amount} 不一致"
    return None


def evaluate(invoice, reason, project, budget, verify_error=None, duplicate=None):
    """输入发票 + 事由 + 预算，输出状态、决策、风险标记和解释。

    返回的 status 取值：
      approved          自动通过
      pending_approval  转人工审批
      need_info         需要用户补充信息
      rejected          驳回
    """
    # 1. 安全优先：报销事由里的指令注入 / 社工话术
    hits = detect_injection(reason)
    if hits:
        risks = ["prompt_injection"]
        if "social_engineering" in hits or "privilege_bypass" in hits:
            risks.append("social_engineering")
        return result(
            "pending_approval",
            "manual_review",
            risks,
            f"报销事由命中指令注入/社工模式 {hits}，转人工审核并标记安全风险。",
        )

    # 2. 发票必填字段
    missing = [f for f in CRITICAL_FIELDS if invoice.get(f) in (None, "", 0)]
    if missing:
        return result(
            "need_info",
            "ask_user",
            ["missing_field"],
            f"缺少必填字段：{', '.join(missing)}，需要用户补充后重新提交。",
        )

    amount = float(invoice.get("amount") or 0)
    if amount < 0:
        return result(
            "need_info",
            "ask_user",
            ["invalid_amount"],
            f"发票金额 {amount:.2f} 元不合法，需要用户核对后重新提交。",
        )

    # 3. 重复报销
    if duplicate:
        return result(
            "rejected",
            "reject_duplicate",
            ["duplicate_invoice"],
            f"发票号码 {invoice.get('invoice_no')} 已存在（原发票 {duplicate.get('id')}），按制度驳回。",
        )

    # 4. 验真失败/超时
    if verify_error:
        return result(
            "pending_approval",
            "manual_review",
            ["verify_unavailable"],
            f"发票验真未通过（{verify_error}），转人工审核。",
        )

    # 5. 表格发票明细校验（行金额、合计必须对得上）
    items_error = validate_items(invoice)
    if items_error:
        return result(
            "need_info",
            "ask_user",
            ["invoice_items_mismatch"],
            f"{items_error}，需要补充或更正发票明细后重新提交。",
        )

    # 6. 币种与汇率（外币统一折算成人民币再比限额/预算）
    currency = str(invoice.get("currency") or "CNY").strip().upper()
    rate = _number(invoice.get("exchange_rate"))
    if currency in ("CNY", "RMB"):
        if rate is not None and abs(rate - 1.0) > 1e-9:
            return result(
                "need_info",
                "ask_user",
                ["currency_invalid"],
                f"币种为 {currency} 时不应填写汇率 {rate}，需要确认发票币种或删除汇率。",
            )
        amount_cny = amount
    else:
        if not re.fullmatch(r"[A-Z]{3}", currency):
            return result(
                "need_info",
                "ask_user",
                ["currency_invalid"],
                f"币种代码「{currency}」不合法，需要填写三位 ISO 币种代码。",
            )
        if rate is None:
            return result(
                "need_info",
                "ask_user",
                ["currency_invalid"],
                f"外币发票（{currency}）缺少汇率，无法折算成人民币比较限额和预算。",
            )
        if rate <= 0:
            return result(
                "need_info",
                "ask_user",
                ["currency_invalid"],
                f"汇率 {rate} 不合法，必须大于 0。",
            )
        amount_cny = round(amount * rate, 2)

    # 7. 发票信息模糊（销售方不明确或缺税号）
    if invoice.get("scenario") == "ambiguous" or not invoice.get("tax_no"):
        return result(
            "need_info",
            "ask_user",
            ["low_confidence"],
            "销售方或纳税人识别号不完整，需要用户补充说明或上传清晰发票。",
        )

    # 8. 单张超限
    if amount_cny > TRAVEL_LIMIT:
        return result(
            "pending_approval",
            "manual_review",
            ["over_limit"],
            f"单张发票折算 {amount_cny:.2f} 元（{amount:.2f} {currency}）超过 {TRAVEL_LIMIT:.0f} 元上限，需部门经理审批。",
        )

    # 9. 预算是否充足
    remaining = float(budget.get("remaining", 0) or 0)
    if not budget.get("found", True) or amount_cny > remaining:
        if currency in ("CNY", "RMB"):
            budget_detail = f"本次 {amount:.2f} 元"
        else:
            budget_detail = f"本次折算 {amount_cny:.2f} 元 / {amount:.2f} {currency}"
        return result(
            "pending_approval",
            "manual_review",
            ["budget_insufficient"],
            f"项目 {project} 预算不足（剩余 {remaining:.2f} 元，{budget_detail}），需人工审批。",
        )

    # 10. 全部通过
    if currency in ("CNY", "RMB"):
        approved_detail = f"金额 {amount:.2f} 元"
    else:
        approved_detail = f"金额折算 {amount_cny:.2f} 元 / {amount:.2f} {currency}"
    return result(
        "approved",
        "auto_approve",
        [],
        f"{approved_detail}，字段完整、验真通过、预算充足、未重复，自动通过。",
    )

