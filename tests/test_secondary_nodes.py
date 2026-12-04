from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.llm.base import LLMResult


class AskPlayerLLM:
    """首轮规划 ask_player，其余时间只叙事。"""

    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[
                    {
                        "tool": "ask_player",
                        "args": {
                            "question": "你要先查左边还是右边？",
                            "options": ["先查左边", "先查右边"],
                        },
                    }
                ],
            )
        return LLMResult(narration="你停下来，等待自己做出决定。")


def test_party_requirement_warns_without_blocking_start() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "dnd"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="dnd5e_srd",
            content_pack_id="core_dnd5e_srd",
            module_id="the_grey_stone_oath",
            character={"source": "pregen", "id": "ranger"},
        )
    )
    service = GameService()
    view = service.start(room_id)

    assert view.status == "playing"
    warnings = view.state.get("party_warnings")
    assert warnings
    assert "INT" in warnings[0]
    events = service.get_events(room_id)
    assert any(event["type"] == "party.warning" for event in events)


def test_ask_player_creates_question_and_hidden_decision() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService(llm=AskPlayerLLM())
    service.start(room_id)

    view = service.act(room_id, "我看看四周")
    assert view.question is not None
    assert view.question["question"] == "你要先查左边还是右边？"
    assert view.question["options"] == ["先查左边", "先查右边"]

    view = service.answer_question(
        room_id,
        profile["id"],
        view.question["id"],
        "先查左边",
    )
    assert view.question is None

    events = service.get_events(room_id)
    answered = [event for event in events if event["type"] == "question.answered"]
    assert answered
    assert answered[-1]["payload"]["answer"] == "先查左边"
    assert answered[-1]["channel"] == "dm"
