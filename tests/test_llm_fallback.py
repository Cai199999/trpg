from app.application.game_service import GameService
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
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


class _NarrateOnceFailingLLM:
    """规划正常掷骰，但第一次叙事超时；第二次同行动恢复正常。"""

    def __init__(self) -> None:
        self.narrate_calls = 0

    def respond(self, context: dict) -> LLMResult:
        phase = context.get("phase")
        if phase == "plan":
            return LLMResult(
                narration="",
                tool_calls=[{"tool": "roll_dice", "args": {"expr": "1d100"}}],
            )
        if phase == "narrate":
            self.narrate_calls += 1
            if self.narrate_calls == 1:
                raise RuntimeError("upstream timeout")
            return LLMResult(narration="你再次查看日志，纸页间掉出一张潮掉的航线图。")
        return LLMResult(narration="灯塔在雨里明灭。")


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
    # 开场白改用模组自带的固定开场，不再把错误文案当成 GM 叙事。
    assert view.messages[0].kind == "narration"
    assert view.messages[0].text
    assert "超时" not in view.messages[0].text
    # 另发一条玩家可见的系统消息，说明降级与恢复方式。
    notices = [message for message in view.messages if message.kind == "system"]
    assert any("超时" in message.text for message in notices)
    events = service.get_events(created.session_id)
    fallback = next(event for event in events if event["type"] == "llm.fallback")
    assert fallback["payload"]["error_kind"] == "timeout"


def test_quota_error_is_explained_to_player() -> None:
    service = GameService(llm=_QuotaLLM())
    created = service.create_session()

    view = service.start(created.session_id)

    assert view.status == "playing"
    notices = [message for message in view.messages if message.kind == "system"]
    assert any("额度不足" in message.text for message in notices)
    assert any("已改用模组预设开场" in message.text for message in notices)
    events = service.get_events(created.session_id)
    fallback = next(event for event in events if event["type"] == "llm.fallback")
    assert fallback["payload"]["error_kind"] == "quota"


def test_narration_failure_does_not_consume_turn() -> None:
    """叙事失败不发 GM 台词、不推进软时钟，也不污染重复行动缓存。"""
    llm = _NarrateOnceFailingLLM()
    service = GameService(llm=llm)
    created = service.create_session()
    started = service.start(created.session_id)
    clock_before = int(started.state["clock_min"])

    first = service.act(created.session_id, "我调查守塔人的日志")
    assert first.state["clock_min"] == clock_before
    assert any(
        message.kind == "system" and "超时" in message.text
        for message in first.messages
    )
    with db_session() as session:
        room = session.get(Room, created.session_id)
        assert "node_attempts" not in (room.state_json or {})

    # 同一行动可以完整重试，不会被当成“重复行动”复述失败回合。
    second = service.act(created.session_id, "我调查守塔人的日志")
    assert second.state["clock_min"] == clock_before + 1
    assert not any("你重复了刚才的做法" in message.text for message in second.messages)
    assert any("航线图" in message.text for message in second.messages)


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
