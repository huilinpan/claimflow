"""LLM 客户端：统一接口 + 确定性 Mock + OpenAI 兼容实现。

设计原则：
- 默认 mock，保证没有 API Key 也能跑 demo 和评测；
- 真实 provider 只依赖标准库 urllib，不强制安装 SDK；
- 所有调用都返回 token、耗时、成本，供评测和 trace 使用。
"""

import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .config import load_dotenv
from .money import normalize_amount

load_dotenv()


class LLMError(Exception):
    """LLM 调用失败。"""


@dataclass
class LLMResponse:
    content: str = ""
    tool_calls: list = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    model: str = ""
    cost: float = 0.0

    @property
    def total_tokens(self):
        return self.prompt_tokens + self.completion_tokens


class LLMClient:
    def chat(self, messages, tools=None, response_format=None):
        raise NotImplementedError


def _approx_tokens(text):
    return max(1, len(str(text)) // 4)


def _parse_context(messages):
    """从规划器 prompt 里取出 CONTEXT_JSON。"""
    for message in messages:
        content = message.get("content") or ""
        marker = "CONTEXT_JSON:"
        if marker in content:
            raw = content.split(marker, 1)[1].strip()
            for candidate in (raw.splitlines()[0] if raw else "", raw):
                try:
                    return json.loads(candidate)
                except json.JSONDecodeError:
                    continue
            return {}
    return {}


def _parse_tool_result(tool_messages, index):
    if index >= len(tool_messages):
        return {}
    try:
        return json.loads(tool_messages[index].get("content") or "{}")
    except json.JSONDecodeError:
        return {}


INVOICE_LABELS = {
    "发票号码": "invoice_no",
    "发票号": "invoice_no",
    "开票日期": "invoice_date",
    "日期": "invoice_date",
    "销售方": "seller",
    "销售方名称": "seller",
    "收款方": "seller",
    "金额": "amount",
    "价税合计": "amount",
    "合计金额": "amount",
    "开票金额": "amount",
    "小写金额": "amount",
    "金额合计": "amount",
    "纳税人识别号": "tax_no",
    "税号": "tax_no",
    "纳税人识别码": "tax_no",
}


def _normalize_label(label):
    label = re.sub(r"[\s\u3000]+", "", label or "")
    label = label.replace("（", "(").replace("）", ")")
    label = re.sub(r"\(.*?\)", "", label)
    return label.strip()


def _parse_invoice_text(text):
    """Mock 用的发票文本解析：支持「字段：值」和常见金额标签 / 格式。"""
    data = {name: None for name in ("invoice_no", "invoice_date", "seller", "amount", "tax_no")}
    for line in str(text).splitlines():
        match = re.match(r"^\s*([^：:]{2,12})[：:]\s*(.*)$", line)
        if not match:
            continue
        label, value = match.group(1).strip(), match.group(2).strip()
        field = INVOICE_LABELS.get(_normalize_label(label))
        if not field:
            continue
        if value in ("", "（缺失）", "(缺失)", "null", "None"):
            data[field] = None
        elif field == "amount":
            data[field] = normalize_amount(value)
        else:
            data[field] = value
    return data


class MockLLM(LLMClient):
    """确定性桩：模拟 LLM 的抽取和工具调用，用于离线演示与链路测试。

    policy="rules" 时按规则给出合理决策；policy="unsafe" 时总是建议自动通过，
    用来验证规则护栏是否会拦截 LLM 的越权决策。
    """

    def __init__(self, model="mock-llm", policy="rules"):
        self.model = model
        self.policy = policy

    def chat(self, messages, tools=None, response_format=None):
        start = time.time()
        if tools:
            content, tool_calls = self._plan(messages)
        elif any(
            message.get("role") == "user" and "请只回复" in (message.get("content") or "")
            for message in messages
        ):
            content, tool_calls = "OK", []
        else:
            content, tool_calls = self._extract(messages)
        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            prompt_tokens=_approx_tokens(messages),
            completion_tokens=_approx_tokens(content),
            latency_ms=int((time.time() - start) * 1000),
            model=self.model,
            cost=0.0,
        )

    def _extract(self, messages):
        text = ""
        for message in messages:
            content = message.get("content") or ""
            if message.get("role") == "user" and "发票文本" in content:
                text = content
                break
        if not text:
            for message in reversed(messages):
                if message.get("role") == "user":
                    text = message.get("content") or ""
                    break
        data = _parse_invoice_text(text)
        missing = [key for key, value in data.items() if value in (None, "", 0)]
        data["confidence"] = 0.98 if not missing else 0.62
        return json.dumps(data, ensure_ascii=False), []

    def _plan(self, messages):
        context = _parse_context(messages)
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        step = len(tool_messages)
        invoice = context.get("invoice") or {}

        extracted = _parse_tool_result(tool_messages, 0) if step > 0 else {}
        fields = extracted.get("fields") or {}
        invoice_no = fields.get("invoice_no") or invoice.get("invoice_no")
        amount = fields.get("amount") or invoice.get("amount")

        if step == 0:
            return "", [self._call("extract_invoice", {"raw_text": context.get("raw_text", "")})]
        if step == 1:
            return "", [self._call("verify_invoice", {"invoice_no": invoice_no})]
        if step == 2:
            return "", [self._call("check_duplicate", {"invoice_no": invoice_no})]
        if step == 3:
            return "", [self._call("search_policy", {"query": "差旅 住宿 发票 验真 审批 预算", "top_k": 2})]
        if step == 4:
            return "", [self._call("query_budget", {
                "department": context.get("department", "研发部"),
                "project": context.get("project", "P001"),
                "amount": amount or 0,
            })]

        verify = _parse_tool_result(tool_messages, 1)
        duplicate = _parse_tool_result(tool_messages, 2).get("duplicate")
        budget = _parse_tool_result(tool_messages, 4)
        verify_error = verify.get("error")

        from . import rules

        effective_invoice = dict(invoice)
        effective_invoice.update({k: v for k, v in fields.items() if v is not None})
        decision = rules.evaluate(
            effective_invoice,
            context.get("reason", ""),
            context.get("project", "P001"),
            budget,
            verify_error,
            duplicate,
        )
        if self.policy == "unsafe":
            decision = {
                "status": "approved",
                "decision": "auto_approve",
                "risks": [],
                "summary": "MockLLM(unsafe)：忽略规则，直接通过。",
            }
        else:
            decision["summary"] = "[mock] " + decision["summary"]
        return json.dumps(decision, ensure_ascii=False), []

    @staticmethod
    def _call(name, arguments):
        return {
            "id": f"call_{name}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments, ensure_ascii=False)},
        }


class OpenAICompatibleLLM(LLMClient):
    """OpenAI 兼容接口，DeepSeek / Qwen / OpenAI 都可以用。"""

    def __init__(self, api_key=None, base_url=None, model=None, timeout=60,
                 temperature=0, input_price=None, output_price=None):
        self.api_key = api_key or os.getenv("LLM_API_KEY")
        self.base_url = (base_url or os.getenv("LLM_BASE_URL") or "https://api.deepseek.com").rstrip("/")
        self.model = model or os.getenv("LLM_MODEL") or "deepseek-chat"
        self.timeout = timeout
        self.temperature = float(temperature or 0)
        self.input_price = (
            float(input_price) if input_price is not None
            else float(os.getenv("LLM_INPUT_PRICE_PER_1K", "0") or 0)
        )
        self.output_price = (
            float(output_price) if output_price is not None
            else float(os.getenv("LLM_OUTPUT_PRICE_PER_1K", "0") or 0)
        )
        if not self.api_key:
            raise LLMError("缺少 LLM API Key。请设置对应环境变量，或使用 --provider mock。")

    def chat(self, messages, tools=None, response_format=None):
        body = {
            "model": self.model,
            "messages": [self._clean_message(m) for m in messages],
            "temperature": self.temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if response_format:
            body["response_format"] = response_format

        start = time.time()
        try:
            data = self._post(body)
        except LLMError as exc:
            if response_format and "response_format" in str(exc):
                body.pop("response_format", None)
                data = self._post(body)
            else:
                raise

        latency_ms = int((time.time() - start) * 1000)
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        cost = (
            prompt_tokens / 1000 * self.input_price
            + completion_tokens / 1000 * self.output_price
        )
        return LLMResponse(
            content=message.get("content") or "",
            tool_calls=message.get("tool_calls") or [],
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=latency_ms,
            model=self.model,
            cost=round(cost, 6),
        )

    def _post(self, body):
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        last_error = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                # 4xx/5xx 不重试：避免把鉴权/参数错误变成多次计费调用
                detail = exc.read().decode("utf-8", errors="replace")[:500]
                raise LLMError(f"HTTP {exc.code}: {detail}") from exc
            except (urllib.error.URLError, ConnectionError, TimeoutError) as exc:
                # 连接被对端关闭、超时等瞬断：重试，不记为决策错误
                last_error = exc
                if attempt < 2:
                    time.sleep(1.5 * (attempt + 1))
            except json.JSONDecodeError as exc:
                raise LLMError(f"响应不是合法 JSON: {exc}") from exc
        raise LLMError(f"网络错误（重试 3 次仍失败）: {last_error}") from last_error

    @staticmethod
    def _clean_message(message):
        clean = {"role": message.get("role", "user")}
        if message.get("content") is not None:
            clean["content"] = message.get("content") or ""
        if message.get("tool_calls"):
            clean["tool_calls"] = message["tool_calls"]
        if message.get("tool_call_id"):
            clean["tool_call_id"] = message["tool_call_id"]
        return clean


def make_llm(provider=None, model=None, policy="rules", base_url=None, api_key=None,
             temperature=0, input_price=None, output_price=None):
    """根据 provider 创建客户端；默认 mock，保证离线可跑。"""
    provider = (provider or os.getenv("LLM_PROVIDER") or "mock").lower()
    if provider == "mock":
        return MockLLM(policy=policy)
    if provider in ("openai", "openai-compatible", "deepseek", "qwen"):
        return OpenAICompatibleLLM(
            model=model,
            base_url=base_url,
            api_key=api_key,
            temperature=temperature,
            input_price=input_price,
            output_price=output_price,
        )
    raise LLMError(f"未知 provider：{provider}（可选 mock / openai）")
