import copy
from typing import Any

from app.application.game_service import GameService
from app.application.keeper_policy import keeper_contract
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.domain.story_graph import select_ending
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.session import db_session


def test_select_ending_prefers_guaranteed_when_nothing_eligible() -> None:
    run_sheet = {
        "endings": [
            {"id": "normal", "condition": "flag:never"},
            {"id": "fallback", "guaranteed": True},
            {"id": "default", "default": True},
        ]
    }
    ending = select_ending(run_sheet, {}, "auto", "随便看看")
    assert ending is not None
    assert ending["id"] == "fallback"


def test_eligible_ending_still_wins_over_guaranteed() -> None:
    run_sheet = {
        "endings": [
            {"id": "normal", "keywords": ["走"]},
            {"id": "fallback", "guaranteed": True},
        ]
    }
    ending = select_ending(run_sheet, {}, "auto", "我走")
    assert ending is not None
    assert ending["id"] == "normal"


def test_coc_module_has_guaranteed_ending() -> None:
    pack = ContentPackLoader().get("core_coc7e")
    module = pack.module("the_thirteenth_bell")
    assert any(ending.get("guaranteed") for ending in module.data["endings"])


def test_guide_threshold_default_is_ten() -> None:
    assert settings.guide_replan_threshold == 10


def _coc_room() -> tuple[int, dict]:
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
    return room_id, profile


def _run_tool(
    service: GameService, session_id: int, tool: str, args: dict[str, Any]
) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        assert room is not None
        member = service.repo.get_member(db, room.id)
        assert member is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


def test_guaranteed_ending_triggers_item_settlement() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room_character = service.repo.get_room_character(session, room_id)
        assert room_character is not None
        sheet = copy.deepcopy(room_character.state_json or {})
        sheet.setdefault("derived", {})["san"] = 40
        service.repo.update_character(session, room_character, sheet)
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        item = service.repo.create_item(
            session,
            room,
            owner_profile_id=profile["id"],
            container="personal",
            item_type="session_item",
            name="测试道具",
            description="",
            uses_remaining=1,
            effects=[{"path": "derived.san", "op": "add", "value_expr": "1d3"}],
            visibility="personal",
        )
        item_id = item.id
    used = service.use_item(room_id, profile["id"], item_id)
    assert used["effect"]["applied"]
    assert _san(service, room_id) > 40

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        run_sheet = copy.deepcopy(room.run_sheet_json)
        for node in run_sheet["key_nodes"]:
            if node["id"] == "kn_01":
                node["links"] = [
                    {
                        "to": "kn_02",
                        "condition": "flag:never_happens",
                    }
                ]
        for ending in run_sheet["endings"]:
            ending["condition"] = "flag:never_happens"
            ending["keywords"] = []
            ending["default"] = False
            if ending["id"] == "ending_forgotten":
                ending["guaranteed"] = True
        service.repo.update_run_sheet(session, room, run_sheet)
        state = dict(room.state_json or {})
        state["guide_attempts"] = {}
        state["turns_since_progress"] = 0
        service.repo.update_state(session, room, state)

    result = _run_tool(
        service, room_id, "resolve_node", {"node_id": "kn_01", "outcome": "auto"}
    )
    assert result["ok"] is True
    assert _san(service, room_id) == 40
    events = service.get_events(room_id)
    types = [event["type"] for event in events]
    assert "ending.guaranteed_entered" in types
    assert "adventure.rollback_triggered" in types
    assert "item.expired" in types


def _san(service: GameService, room_id: int) -> int:
    with db_session() as session:
        room_character = service.repo.get_room_character(session, room_id)
        assert room_character is not None
        return int((room_character.state_json or {})["derived"]["san"])


def test_keeper_contract_has_guidance_principles() -> None:
    contract = keeper_contract("coc7e")
    assert contract is not None
    text = "\n".join(contract["principles"])
    assert "世界优先" in text
    assert "不替玩家决策" in text
    assert "失败改变世界" in text
    assert "开放式收尾" in text
