"""LLM 发票抽取：结构化输出 + 校验 + 重试 + 回退。"""

import json
import re

from . import tools
from .money import normalize_amount

REQUIRED_FIELDS = ["invoice_no", "invoice_date", "seller", "amount", "tax_no"]

SYSTEM_PROMPT = """你是企业报销系统的发票抽取器。
只输出一个 JSON 对象，不要输出解释、Markdown 或代码块。
JSON 字段固定为：invoice_no、invoice_date、seller、amount、tax_no、confidence。
找不到的字段填 null，不要编造。amount 必须是数字，confidence 是 0 到 1 的小数。"""


class ExtractionError(Exception):
    """抽取失败且没有可用的回退数据。"""


def _strip_code_fence(text):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def _normalize(data):
    if not isinstance(data, dict):
        raise ValueError("输出不是 JSON 对象")
    fields = {}
    for name in REQUIRED_FIELDS:
        fields[name] = data.get(name)
    amount = fields.get("amount")
    if amount in (None, ""):
        fields["amount"] = None
    else:
        normalized = normalize_amount(amount)
        if normalized is None:
            if isinstance(amount, str) and amount.strip().lower() in ("（缺失）", "(缺失)", "null", "none", "n/a"):
                fields["amount"] = None
            else:
                raise ValueError(f"amount 不是数字：{amount!r}")
        else:
            fields["amount"] = normalized
    confidence = data.get("confidence", 0.0)
    try:
        confidence = min(1.0, max(0.0, float(confidence)))
    except (TypeError, ValueError):
        confidence = 0.0
    missing = [name for name in REQUIRED_FIELDS if fields.get(name) in (None, "", 0)]
    return fields, missing, confidence


def extract_with_llm(raw_text, llm, fallback_invoice=None):
    """调用 LLM 抽取；失败时回退到确定性的 tools.extract_invoice。"""
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": f"发票文本：\n{raw_text}\n\n请输出 JSON。"},
    ]
    last_error = None

    for _ in range(2):
        try:
            response = llm.chat(messages, response_format={"type": "json_object"})
            payload = json.loads(_strip_code_fence(response.content))
            fields, missing, confidence = _normalize(payload)
            return {
                "fields": fields,
                "missing": missing,
                "confidence": confidence,
                "source": "llm",
                "usage": {
                    "prompt_tokens": response.prompt_tokens,
                    "completion_tokens": response.completion_tokens,
                    "latency_ms": response.latency_ms,
                    "cost": response.cost,
                    "model": response.model,
                },
            }
        except (json.JSONDecodeError, ValueError, TypeError) as exc:
            last_error = exc
            messages.append({"role": "assistant", "content": "上一轮输出不合法。"})
            messages.append({"role": "user", "content": f"错误：{exc}。请只输出合法 JSON，不要代码块。"})

    if fallback_invoice is not None:
        result = tools.extract_invoice(fallback_invoice)
        result["source"] = "fallback"
        result["error"] = str(last_error)
        result["usage"] = None
        return result

    raise ExtractionError(f"LLM 抽取失败且无回退数据：{last_error}")
