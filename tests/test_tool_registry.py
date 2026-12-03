from typing import Any

from app.application.game_service import GameService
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


def test_tool_must_be_allowed_by_current_ruleset() -> None:
    service = GameService()
    created = service.create_session()

    result = _run_tool(service, created.session_id, "dnd_attack", {})

    assert result["ok"] is False
    assert "不允许" in result["error"]


def test_tool_args_are_validated() -> None:
    service = GameService()
    created = service.create_session()

    result = _run_tool(
        service,
        created.session_id,
        "check_skill",
        {"skill": "athletics", "dc": "not-a-number"},
    )

    assert result["ok"] is False
    assert "参数非法" in result["error"]


def test_update_character_writes_live_state_and_event() -> None:
    service = GameService()
    created = service.create_session()

    result = _run_tool(
        service,
        created.session_id,
        "update_character",
        {"field": "hp", "delta": -5},
    )

    assert result["ok"] is True
    view = service.get_session(created.session_id)
    assert view.character.hp == 7
    events = service.get_events(created.session_id)
    changed = [event for event in events if event["type"] == "state.changed"]
    assert changed[-1]["payload"]["before"] == 12
    assert changed[-1]["payload"]["after"] == 7


def test_check_event_carries_ruleset_pin() -> None:
    service = GameService()
    created = service.create_session()

    result = _run_tool(
        service,
        created.session_id,
        "check_skill",
        {"skill": "athletics", "dc": 50},
    )
    assert result["ok"] is True

    events = service.get_events(created.session_id)
    checks = [event for event in events if event["type"] == "check.resolved"]
    assert checks[-1]["ruleset_id"] == "d100_core"
    assert checks[-1]["ruleset_version"] == "0.1.0"
