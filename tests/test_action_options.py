import json

from app.application.action_option_agent import extract_action_options
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session


def test_extract_action_options_filters_and_caps() -> None:
    def call_model(messages: list[dict[str, str]]) -> str:
        return json.dumps(
            {
                "summary": "门厅里有湿脚印。",
                "options": [
                    "我蹲下检查脚印。",
                    "",
                    "我检查脚印。",
                    "我问维尔太太。",
                    "我上楼。",
                ],
            },
            ensure_ascii=False,
        )

    result = extract_action_options(call_model, narration="门厅里有湿脚印。")
    assert result["summary"] == "门厅里有湿脚印。"
    assert result["options"] == ["我蹲下检查脚印。", "我检查脚印。", "我问维尔太太。"]


def test_action_options_are_written_to_state() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.action_option_agent.generate = lambda **kwargs: {
        "summary": "门厅里有湿脚印。",
        "options": ["我蹲下检查脚印。", "我问维尔太太。", "我上楼查看。"],
        "source": "agent",
    }
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        options = (room.state_json or {}).get("action_options") or {}
        assert options.get("options")
        assert options.get("source") == "agent"

    service.act(room_id, "我调查钟楼门上的抓痕", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        options = (room.state_json or {}).get("action_options") or {}
        assert options.get("turn_id")
