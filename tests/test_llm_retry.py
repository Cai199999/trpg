import httpx
import pytest

from app.config import settings
from app.infrastructure.llm import openai_compat


def test_malformed_json_retries_once_and_merges_usage(monkeypatch) -> None:
    client = openai_compat.OpenAICompatibleClient()
    responses = iter(
        [
            (
                "这不是 JSON",
                {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
            ),
            (
                '{"narration":"雨声更近了。"}',
                {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
            ),
        ]
    )
    calls: list[tuple[list[dict], dict]] = []

    def fake_request(messages, **kwargs):
        calls.append((messages, kwargs))
        return next(responses)

    monkeypatch.setattr(client, "_request", fake_request)

    result = client.respond({"phase": "narrate"})

    assert result.narration == "雨声更近了。"
    assert len(calls) == 2
    assert calls[0][1]["max_tokens"] == settings.llm_narrate_max_tokens
    assert result.usage["prompt_tokens"] == 21
    assert result.usage["completion_tokens"] == 5
    assert result.usage["total_tokens"] == 26


def test_plan_malformed_json_retries_with_tool_calls(monkeypatch) -> None:
    client = openai_compat.OpenAICompatibleClient()
    responses = iter(
        [
            (
                "not json",
                {"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6},
            ),
            (
                '{"tool_calls":[{"tool":"roll_dice","args":{"expr":"1d100"}}]}',
                {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
            ),
        ]
    )
    budgets: list[int] = []

    def fake_request(messages, **kwargs):
        budgets.append(kwargs["max_tokens"])
        return next(responses)

    monkeypatch.setattr(client, "_request", fake_request)

    result = client.respond({"phase": "plan"})

    assert result.tool_calls[0]["tool"] == "roll_dice"
    assert budgets == [
        settings.llm_plan_max_tokens,
        settings.llm_plan_max_tokens,
    ]


def test_transient_503_is_retried_then_succeeds(monkeypatch) -> None:
    real_client = httpx.Client
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, request=request)
        return httpx.Response(
            200,
            request=request,
            json={
                "choices": [{"message": {"content": '{"narration":"雨停了。"}'}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 3,
                    "total_tokens": 13,
                },
            },
        )

    monkeypatch.setattr(
        openai_compat.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(openai_compat.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(settings, "llm_max_retries", 2)

    result = openai_compat.OpenAICompatibleClient().respond({"phase": "narrate"})

    assert result.narration == "雨停了。"
    assert len(calls) == 2
    assert result.usage["total_tokens"] == 13


def test_quota_error_is_not_retried(monkeypatch) -> None:
    """402 重试只会放大成本，必须立即交给上层降级。"""
    real_client = httpx.Client
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(402, request=request)

    monkeypatch.setattr(
        openai_compat.httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(openai_compat.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(settings, "llm_max_retries", 3)

    with pytest.raises(httpx.HTTPStatusError):
        openai_compat.OpenAICompatibleClient().respond({"phase": "narrate"})

    assert len(calls) == 1
