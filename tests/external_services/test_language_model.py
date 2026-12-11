import json

import httpx
import pytest

from backend.settings import Settings
from backend.external_services.language_model import LLMClient, LLMError


def _settings(**kw):
    base = dict(llm_base_url="http://fake/v1", llm_api_key="k", llm_model="m", llm_basic_user="",
                llm_basic_password="", llm_timeout=5.0, llm_reasoning_effort="none")
    base.update(kw)
    return Settings(**base)


def _completion(text):
    return {"id": "x", "object": "chat.completion", "created": 0, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}]}


def _sse(pieces):
    lines = []
    for p in pieces:
        d = {"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "m",
             "choices": [{"index": 0, "delta": {"content": p}, "finish_reason": None}]}
        lines.append("data: " + json.dumps(d, ensure_ascii=False) + "\n\n")
    lines.append("data: [DONE]\n\n")
    return "".join(lines).encode()


def test_chat_sends_reasoning_effort_and_json_mode():
    seen = {}

    def handler(req: httpx.Request):
        seen.update(json.loads(req.content))
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json=_completion('{"a": 1}'))

    c = LLMClient(_settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)), backoff=0)
    assert c.chat([{"role": "user", "content": "hi"}], json_mode=True) == '{"a": 1}'
    assert seen["reasoning_effort"] == "none"
    assert seen["response_format"] == {"type": "json_object"}
    assert seen["model"] == "m"
    assert seen["auth"] == "Bearer k"


def test_basic_auth_overrides_bearer():
    seen = {}

    def handler(req):
        seen["auth"] = req.headers.get("authorization")
        return httpx.Response(200, json=_completion("ok"))

    c = LLMClient(_settings(llm_basic_user="u", llm_basic_password="p"),
                  http_client=httpx.Client(transport=httpx.MockTransport(handler)), backoff=0)
    c.chat([{"role": "user", "content": "hi"}])
    assert seen["auth"] == "Basic dTpw"  # base64("u:p")


def test_no_reasoning_field_when_empty():
    seen = {}

    def handler(req):
        seen.update(json.loads(req.content))
        return httpx.Response(200, json=_completion("ok"))

    c = LLMClient(_settings(llm_reasoning_effort=""), http_client=httpx.Client(transport=httpx.MockTransport(handler)),
                  backoff=0)
    c.chat([{"role": "user", "content": "hi"}])
    assert "reasoning_effort" not in seen


def test_retry_then_success():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json=_completion("наконец"))

    c = LLMClient(_settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)), retries=2, backoff=0)
    assert c.chat([{"role": "user", "content": "hi"}]) == "наконец"
    assert calls["n"] == 3


def test_error_after_retries():
    def handler(req):
        raise httpx.ConnectError("нет связи")

    c = LLMClient(_settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)), retries=1, backoff=0)
    with pytest.raises(LLMError):
        c.chat([{"role": "user", "content": "hi"}])


def test_stream_collects_pieces():
    def handler(req):
        assert json.loads(req.content)["stream"] is True
        return httpx.Response(200, content=_sse(["Ну ", "здравствуй", ", голубчик."]),
                              headers={"content-type": "text/event-stream"})

    c = LLMClient(_settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)), backoff=0)
    assert "".join(c.stream([{"role": "user", "content": "hi"}])) == "Ну здравствуй, голубчик."


def test_stream_error_raises_llmerror():
    def handler(req):
        return httpx.Response(500, json={"error": "boom"})

    c = LLMClient(_settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)), retries=1, backoff=0)
    with pytest.raises(LLMError):
        list(c.stream([{"role": "user", "content": "hi"}]))


def test_no_retry_on_auth_error():
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(401, json={"error": "bad key"})

    c = LLMClient(_settings(), http_client=httpx.Client(transport=httpx.MockTransport(handler)), retries=2, backoff=0)
    with pytest.raises(LLMError):
        c.chat([{"role": "user", "content": "hi"}])
    assert calls["n"] == 1


def test_rate_limit_is_not_retried_and_reports_wait():
    import httpx, openai
    from backend.external_services.language_model import LLMClient, RateLimited
    from backend.settings import Settings
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(429, headers={"retry-after": "17"}, json={"error": {"message": "TPM"}})
    client = LLMClient(Settings(llm_base_url="http://x/v1", llm_model="m"),
                       http_client=httpx.Client(transport=httpx.MockTransport(handler)), backoff=0)
    try:
        client.chat([{"role": "user", "content": "hi"}])
        assert False
    except RateLimited as e:
        assert e.retry_after == 17
    assert len(calls) == 1
