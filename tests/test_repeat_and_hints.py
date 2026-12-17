from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.infrastructure.llm.base import LLMResult


class PsychologyLLM:
    """首轮一定掷心理学，但不结算节点，用来验证重复尝试拦截。"""

    def respond(self, context: dict) -> LLMResult:
        phase = context.get("phase")
        if phase == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "coc_check",
                        "args": {
                            "kind": "skill",
                            "skill": "psychology",
                            "difficulty": "regular",
                        },
                    }
                ],
            )
        if phase == "start":
            return LLMResult(narration="盐沼镇的雨没有停。")
        return LLMResult(narration="你打量着旅店老板，没有看出更多。")


def _profile(slot: str) -> dict:
    return next(
        profile
        for profile in ProfileService().ensure_profiles()
        if profile["slot"] == slot
    )


def _create_room(slot: str, **config) -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=_profile(slot)["id"],
            **config,
        )
    )


def _checks(service: GameService, room_id: int) -> list[dict]:
    return [
        event
        for event in service.get_events(room_id)
        if event["type"] == "check.resolved"
    ]


def test_similar_reason_does_not_roll_again() -> None:
    room_id = _create_room(
        "coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_thirteenth_bell",
        character={"source": "pregen", "id": "reporter"},
    )
    service = GameService(llm=PsychologyLLM())
    service.start(room_id)

    service.act(room_id, "我向旅店老板打听钟声和失踪的人")
    assert len(_checks(service, room_id)) == 1

    # 同一节点、同一理由的变体：不再掷骰，复述上一次叙事。
    view = service.act(room_id, "我向旅店老板打听钟声")

    assert len(_checks(service, room_id)) == 1
    assert view.state["current_node_id"] == "kn_01"
    assert view.messages[-1].role == "KP"
    assert view.messages[-1].text.startswith("你重复了刚才的做法")


def test_trailing_hint_is_split_from_narration() -> None:
    narration = "你推开门，雨声更近了。你可以向玛拉打听，也可以直接去矿坑。"
    text, hint = GameService._split_trailing_hint(narration)

    assert text == "你推开门，雨声更近了。"
    assert hint == "你可以向玛拉打听，也可以直接去矿坑。"


def test_idle_hint_is_a_separate_message(monkeypatch) -> None:
    monkeypatch.setattr(settings, "hint_idle_seconds", 0)
    monkeypatch.setattr(settings, "hint_turns", 1)
    room_id = _create_room(
        "custom",
        ruleset_id="custom_d100",
        content_pack_id="custom_lighthouse",
        module_id="lighthouse_30",
        character={"source": "pregen", "id": "reporter"},
    )
    service = GameService()
    service.start(room_id)

    # 和守塔人闲聊：没有检定、没有节点推进，满足轮次阈值后应收到独立提示。
    view = service.act(room_id, "我向守塔人打听他在哪")

    hints = [message for message in view.messages if message.kind == "hint"]
    assert hints
    assert view.messages[-1].kind == "hint"
    # 提示使用具体场景文案，不出现“需要 XX 能力推进”或内部 reason 字段。
    assert hints[-1].text.strip()
    assert "需要调查" not in hints[-1].text
    assert "能力推进" not in hints[-1].text
    assert "kn_" not in hints[-1].text
    assert set((hints[-1].payload or {}).keys()) == {"text"}
    assert "pending_hint" not in view.state


def test_start_and_action_narration_end_with_question() -> None:
    room_id = _create_room(
        "coc",
        ruleset_id="coc7e",
        content_pack_id="core_coc7e",
        module_id="the_thirteenth_bell",
        character={"source": "pregen", "id": "reporter"},
    )
    service = GameService(llm=PsychologyLLM())
    view = service.start(room_id)
    assert view.messages[0].text.rstrip().endswith(("？", "?"))

    view = service.act(room_id, "我向旅店老板打听钟声和失踪的人")
    assert view.messages[-1].text.rstrip().endswith(("？", "?"))


def test_narration_guard_keeps_existing_question_and_adds_missing_one() -> None:
    from app.application.narration_guard import (
        DEFAULT_GUIDANCE_QUESTION,
        NarrationGuard,
    )

    guard = NarrationGuard()
    assert guard.ensure_question("雨停了。你要先看门，还是先上楼？") == (
        "雨停了。你要先看门，还是先上楼？"
    )
    appended = guard.ensure_question("雨停了。")
    assert appended.endswith(DEFAULT_GUIDANCE_QUESTION)
    assert appended.startswith("雨停了。")
