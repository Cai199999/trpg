from app.application.game_service import GameService
from app.infrastructure.llm.base import LLMResult

SECRET = "他已经被海底的东西改变，不再是人类"


class _FailingLLM:
    def respond(self, context: dict) -> LLMResult:
        raise RuntimeError("upstream timeout")


class _QuotaLLM:
    def respond(self, context: dict) -> LLMResult:
        raise RuntimeError(
            "Client error '402 Payment Required' for url "
            "'https://api.deepseek.com/v1/chat/completions'"
        )


class _LeakyLLM:
    def respond(self, context: dict) -> LLMResult:
        return LLMResult(
            narration=f"你突然知道：{SECRET}。关键节点 kn_01 已解决。",
            tool_calls=[],
        )


def test_llm_failure_falls_back_instead_of_500() -> None:
    service = GameService(llm=_FailingLLM())
    created = service.create_session()

    view = service.start(created.session_id)

    assert view.status == "playing"
    assert view.messages
    assert "超时" in view.messages[0].text
    events = service.get_events(created.session_id)
    fallback = next(event for event in events if event["type"] == "llm.fallback")
    assert fallback["payload"]["error_kind"] == "timeout"


def test_quota_error_is_explained_to_player() -> None:
    service = GameService(llm=_QuotaLLM())
    created = service.create_session()

    view = service.start(created.session_id)

    assert view.status == "playing"
    assert "额度不足" in view.messages[0].text
    events = service.get_events(created.session_id)
    fallback = next(event for event in events if event["type"] == "llm.fallback")
    assert fallback["payload"]["error_kind"] == "quota"


def test_narration_guard_strips_secret_and_node_id() -> None:
    service = GameService(llm=_LeakyLLM())
    created = service.create_session()

    view = service.start(created.session_id)

    texts = [message.text for message in view.messages]
    assert all(SECRET not in text for text in texts)
    assert all("kn_" not in text for text in texts)

    events = service.get_events(created.session_id)
    flagged = [event for event in events if event["type"] == "narration.flagged"]
    assert flagged
    issues = flagged[-1]["payload"]["issues"]
    assert any(issue.startswith("npc_secret") for issue in issues)
    assert any(issue.startswith("node_id") for issue in issues)
