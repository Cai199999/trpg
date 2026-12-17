from typing import Any

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.session import db_session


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


def _room() -> tuple[int, dict]:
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
    GameService().start(room_id, profile_id=profile["id"])
    return room_id, profile


def test_record_world_change_writes_event_and_state() -> None:
    room_id, profile = _room()
    service = GameService()
    result = _run_tool(
        service,
        room_id,
        "record_world_change",
        {
            "kind": "window",
            "description": "走廊尽头的窗户被从外面撬开，窗台留下水痕。",
            "zone_id": "tower_stairs",
        },
    )
    assert result["ok"] is True, result
    assert result["result"]["change"]["kind"] == "window"

    events = service.get_events(room_id)
    assert any(
        event["type"] == "world.change"
        and event["payload"].get("description", "").startswith("走廊尽头")
        for event in events
    )
    with db_session() as db:
        from app.infrastructure.db.models import Room

        room = db.get(Room, room_id)
        assert room is not None
        changes = (room.state_json or {}).get("world_changes") or []
        assert changes
        assert changes[-1]["zone_id"] == "tower_stairs"


def test_record_world_change_rejects_empty_description() -> None:
    room_id, _ = _room()
    service = GameService()
    result = _run_tool(service, room_id, "record_world_change", {"description": ""})
    assert result["ok"] is False


def test_record_world_change_normalizes_internal_node_id_to_scene_zone() -> None:
    room_id, _ = _room()
    service = GameService()
    with db_session() as db:
        from app.infrastructure.db.models import Room

        room = db.get(Room, room_id)
        assert room is not None
        node = ((room.run_sheet_json or {}).get("key_nodes") or [])[0]
    node_id = str(node["id"])
    scene_id = str(node["scene_id"])
    result = _run_tool(
        service,
        room_id,
        "record_world_change",
        {
            "kind": "environment",
            "description": "现场留下被雨泡过的痕迹。",
            "zone_id": node_id,
        },
    )
    assert result["ok"] is True, result
    assert result["result"]["change"]["zone_id"] == scene_id
    events = service.get_events(room_id)
    change_event = next(
        event for event in events if event["type"] == "world.change"
    )
    assert change_event["payload"]["zone_id"] == scene_id
    assert node_id not in str(change_event["payload"])
