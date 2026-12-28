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


def test_visible_interaction_context_and_structured_options() -> None:
    from app.application.action_option_agent import (
        ActionOptionAgent,
        build_visible_interaction_context,
    )

    context = {
        "world": {
            "current_node": {
                "title": "钟楼门厅",
                "guidance": {"standard": "检查门厅里的异常痕迹"},
            },
            "discovered_clues": [{"id": "clue_1", "text": "门厅地板有湿脚印。"}],
            "known_conclusions": [],
            "npcs": [
                {
                    "id": "npc_1",
                    "name": "维尔太太",
                    "role": "房东",
                    "secret": "维尔太太隐瞒了钟楼的维修记录",
                }
            ],
            "inventory": [{"id": "item_1", "name": "手电", "item_type": "item"}],
        },
        "scene_pressure": "normal",
        "check_state": "failure",
        "gm_truth": "隐藏真相不能进入行动提示",
    }
    visible = build_visible_interaction_context(context)
    serialized = str(visible)
    assert "隐藏真相" not in serialized
    assert "隐瞒了钟楼" not in serialized
    assert visible["current_node"]["title"] == "钟楼门厅"
    assert visible["discovered_clues"][0]["id"] == "clue_1"
    assert visible["npcs"][0]["name"] == "维尔太太"
    assert visible["inventory"][0]["name"] == "手电"
    assert visible["check_outcome"] == "failure"

    result = ActionOptionAgent._normalize_result(
        {
            "summary": "门厅里有湿脚印。",
            "prompt": "你打算先查什么？",
            "options": [
                {"label": "我蹲下检查脚印。", "kind": "inspect", "target": "湿脚印"},
                {"label": "我问维尔太太。", "kind": "talk", "target": "维尔太太"},
            ],
        },
        visible,
    )
    assert result["options"] == ["我蹲下检查脚印。", "我问维尔太太。"]
    assert result["option_details"][0] == {
        "label": "我蹲下检查脚印。",
        "kind": "inspect",
        "target": "湿脚印",
    }
    kinds = {entity["kind"] for entity in result["entities"]}
    assert {"npc", "clue", "item"} <= kinds
    assert all("action" in entity for entity in result["entities"])
    assert "隐藏真相" not in str(result)
