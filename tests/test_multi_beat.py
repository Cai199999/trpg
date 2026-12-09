from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.session import db_session


def _run_tool(
    service: GameService, session_id: int, tool: str, args: dict
) -> dict:
    with db_session() as db:
        room = service.repo.get_room(db, session_id)
        assert room is not None
        member = service.repo.get_member(db, room.id)
        assert member is not None
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        return service.tools.execute(ctx, tool, args)


def test_multi_beat_node_needs_two_resolutions_before_advancing() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    first = _run_tool(
        service, room_id, "resolve_node", {"node_id": "kn_01", "outcome": "success"}
    )
    assert first["ok"] is True
    assert first["result"]["partial"] is True
    assert first["result"]["beats_done"] == 1
    assert first["result"]["beats_required"] == 2

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        assert state["current_node_id"] == "kn_01"
        # 每一拍最多揭示一条核心线索。
        assert "clue_01" in (state.get("clues") or [])
        assert state["node_beats"]["kn_01"] == 1

    second = _run_tool(
        service, room_id, "resolve_node", {"node_id": "kn_01", "outcome": "success"}
    )
    assert second["ok"] is True
    assert not second["result"].get("partial")
    assert second["result"]["next"] in {"kn_02", "kn_03"}

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        state = dict(room.state_json or {})
        assert state["current_node_id"] in {"kn_02", "kn_03"}
        assert "clue_01" in (state.get("clues") or [])
        assert "kn_01" not in (state.get("node_beats") or {})
