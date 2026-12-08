import json

from fastapi.testclient import TestClient

from app.api import routes
from app.application.character_agent_service import CharacterAgentService
from app.config import settings
from app.infrastructure.llm.base import reasoning_effort_param
from app.infrastructure.llm.json_stream import iter_openai_deltas, partial_string


def _events(text: str) -> list[tuple[str, dict]]:
    """把 SSE 响应体拆成 ``(event, data)``；与前端解析逻辑保持同口径。"""
    events: list[tuple[str, dict]] = []
    for frame in text.split("\n\n"):
        event = "message"
        data_lines: list[str] = []
        for line in frame.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
        if data_lines:
            events.append((event, json.loads("\n".join(data_lines))))
    return events


def _coc_profile(client: TestClient) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == "coc")


def test_partial_string_tolerates_split_escapes() -> None:
    full = json.dumps(
        {"reply": '第一行\n"引号" 😀 𝄞', "sheet": {"name": "艾琳"}},
        ensure_ascii=True,
    )
    expected = json.loads(full)["reply"]
    for size in (1, 2, 3, 7, 50):
        emitted = 0
        output = ""
        for index in range(0, len(full), size):
            value = partial_string(full[: index + size], "reply")
            if len(value) > emitted:
                output += value[emitted:]
                emitted = len(value)
        assert output == expected


def test_partial_string_ignores_missing_or_other_keys() -> None:
    assert partial_string('{"sheet": {"name": "A"}}', "reply") == ""
    assert partial_string('{"reply": "ok", "sheet": {}}', "sheet") == ""


def test_iter_openai_deltas_marks_reasoning_and_keeps_content() -> None:
    lines = [
        'data: {"choices":[{"delta":{"reasoning_content":"思考中"}}]}',
        "",
        'data: {"choices":[{"delta":{"content":"你"}}]}',
        'data: {"choices":[{"delta":{"content":"好"}}]}',
        'data: {"choices":[],"usage":{"total_tokens":3}}',
        "data: [DONE]",
    ]

    events = list(iter_openai_deltas(lines))

    assert {"reasoning": True} in events
    assert "".join(item.get("text", "") for item in events) == "你好"
    assert events[-1] == {"usage": {"total_tokens": 3}}


def test_reasoning_effort_param_only_accepts_supported_levels(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_reasoning_effort", "low")
    assert reasoning_effort_param() == {"reasoning_effort": "low"}
    monkeypatch.setattr(settings, "llm_reasoning_effort", "MAX")
    assert reasoning_effort_param() == {"reasoning_effort": "max"}
    monkeypatch.setattr(settings, "llm_reasoning_effort", "medium")
    assert reasoning_effort_param() == {}
    monkeypatch.setattr(settings, "llm_reasoning_effort", "")
    assert reasoning_effort_param() == {}


def test_reasoning_effort_phase_override(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_reasoning_effort", "low")
    monkeypatch.setattr(settings, "llm_plan_reasoning_effort", "max")
    monkeypatch.setattr(settings, "llm_narrate_reasoning_effort", "")

    assert reasoning_effort_param("plan") == {"reasoning_effort": "max"}
    assert reasoning_effort_param("narrate") == {"reasoning_effort": "low"}

    # 非法阶段值回退全局，而不是把 effort 整个丢掉。
    monkeypatch.setattr(settings, "llm_narrate_reasoning_effort", "medium")
    assert reasoning_effort_param("narrate") == {"reasoning_effort": "low"}


def test_character_request_includes_reasoning_effort(monkeypatch) -> None:
    monkeypatch.setattr(settings, "llm_reasoning_effort", "high")
    service = CharacterAgentService()

    payload, _, _ = service._build_deepseek_request(
        "coc",
        [{"role": "user", "content": "我想扮演一个记者"}],
        {},
        {"ruleset": {"name": "CoC", "version": "7"}, "mode": "coc"},
        None,
    )

    assert payload["reasoning_effort"] == "high"


def test_stream_endpoint_mock_returns_delta_and_done(client: TestClient) -> None:
    profile = _coc_profile(client)
    response = client.post(
        "/api/v1/me/characters/chat/stream",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "我想扮演一个记者"}],
        },
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response.text)
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "status"
    assert "delta" in kinds
    assert kinds[-1] == "done"

    done = events[-1][1]
    delta_text = "".join(
        data.get("text", "") for kind, data in events if kind == "delta"
    )
    assert delta_text == done["reply"]
    assert done["sheet"]["name"]
    assert done["trace"]["source"] == "mock"


def test_stream_endpoint_model_streams_reply_and_sheet(
    client: TestClient, monkeypatch
) -> None:
    profile = _coc_profile(client)
    monkeypatch.setattr(settings, "llm_provider", "deepseek")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")

    model_payload = {
        "reply": "我看见你站在雾里，手里攥着一张旧车票。",
        "sheet": {
            "name": "艾琳·布莱克",
            "gender": "女",
            "occupation": "记者",
        },
        "warnings": [],
        "ready": False,
    }
    text = json.dumps(model_payload, ensure_ascii=False)
    chunks = [{"reasoning": True}]
    chunks += [{"text": text[index : index + 5]} for index in range(0, len(text), 5)]
    chunks.append(
        {"usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120}}
    )
    monkeypatch.setattr(
        routes.character_agent_service,
        "_iter_model_stream",
        lambda ctx: iter(chunks),
    )

    response = client.post(
        "/api/v1/me/characters/chat/stream",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "我想扮演一个记者"}],
        },
    )

    assert response.status_code == 200
    events = _events(response.text)
    statuses = [data.get("stage") for kind, data in events if kind == "status"]
    assert "reasoning" in statuses
    delta_text = "".join(
        data.get("text", "") for kind, data in events if kind == "delta"
    )
    assert delta_text == model_payload["reply"]

    done = events[-1][1]
    assert done["reply"].startswith(model_payload["reply"])
    assert done["sheet"]["occupation"] == "记者"
    assert done["sheet"]["name"] == "艾琳·布莱克"
    assert done["trace"]["source"] == "model"
    assert done["trace"]["total_tokens"] == 120


def test_stream_endpoint_falls_back_to_mock(client: TestClient, monkeypatch) -> None:
    profile = _coc_profile(client)
    monkeypatch.setattr(settings, "llm_provider", "deepseek")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")

    def broken_stream(ctx):
        yield {"text": '{"reply": "半个回复'}
        raise RuntimeError("upstream reset")

    monkeypatch.setattr(
        routes.character_agent_service, "_iter_model_stream", broken_stream
    )

    response = client.post(
        "/api/v1/me/characters/chat/stream",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "我想扮演一个记者"}],
        },
    )

    assert response.status_code == 200
    events = _events(response.text)
    statuses = [data.get("stage") for kind, data in events if kind == "status"]
    assert "fallback" in statuses

    done = events[-1][1]
    assert done["trace"]["source"] == "fallback_to_mock"
    assert done["reply"]


def test_stream_endpoint_rejects_unknown_profile(client: TestClient) -> None:
    response = client.post(
        "/api/v1/me/characters/chat/stream",
        json={
            "profile_id": 999999,
            "messages": [{"role": "user", "content": "我想扮演一个记者"}],
        },
    )

    # 校验在请求上下文内同步完成，失败返回普通 JSON，而不是建立 200 事件流。
    assert response.status_code != 200
    assert "text/event-stream" not in response.headers.get("content-type", "")
