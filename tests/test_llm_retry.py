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
    calls: list[list[dict]] = []

    def fake_request(messages):
        calls.append(messages)
        return next(responses)

    monkeypatch.setattr(client, "_request", fake_request)

    result = client.respond({"phase": "narrate"})

    assert result.narration == "雨声更近了。"
    assert len(calls) == 2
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
    monkeypatch.setattr(client, "_request", lambda messages: next(responses))

    result = client.respond({"phase": "plan"})

    assert result.tool_calls[0]["tool"] == "roll_dice"
