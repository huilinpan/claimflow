"""LLM 客户端：瞬断重试，不把网络故障记成决策错误。"""

from __future__ import annotations

import json

from claimflow import llm


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def read(self):
        return json.dumps(self._payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _client():
    return llm.OpenAICompatibleLLM(
        api_key="test-key",
        base_url="https://example.com/v1",
        model="test-model",
    )


def test_chat_retries_connection_reset(monkeypatch):
    calls = {"count": 0}
    payload = {
        "choices": [{"message": {"content": "OK"}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 1},
    }

    def fake_urlopen(request, timeout=None):
        calls["count"] += 1
        if calls["count"] == 1:
            raise ConnectionResetError("Remote end closed connection without response")
        return _FakeResponse(payload)

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    response = _client().chat([{"role": "user", "content": "hi"}])
    assert response.content == "OK"
    assert calls["count"] == 2


def test_chat_does_not_retry_http_error(monkeypatch):
    calls = {"count": 0}

    def fake_urlopen(request, timeout=None):
        calls["count"] += 1
        raise llm.urllib.error.HTTPError(
            url="https://example.com/v1/chat/completions",
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=None,
        )

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    try:
        _client().chat([{"role": "user", "content": "hi"}])
    except llm.LLMError as exc:
        assert "401" in str(exc)
    else:  # pragma: no cover - 401 必须抛错
        raise AssertionError("401 应抛 LLMError")
    assert calls["count"] == 1
