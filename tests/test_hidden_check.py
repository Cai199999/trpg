from typing import Any

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import Event
from app.infrastructure.db.session import db_session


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


def test_hidden_check_is_only_visible_in_dm_channel() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "coc_hidden_check",
        {"kind": "skill", "skill": "spot_hidden", "intent": "investigate"},
    )
    assert result["ok"] is True
    payload = result["result"]
    assert "roll" in payload and "target" in payload

    with db_session() as session:
        events = list(
            session.scalars(
                select(Event).where(Event.room_id == room_id).order_by(Event.seq)
            ).all()
        )
        hidden = [event for event in events if event.type == "check.hidden"]
        assert hidden
        assert hidden[-1].visibility == "dm"
        assert hidden[-1].channel == "dm"
        assert all(event.type != "check.resolved" for event in events)

        messages = service.repo.list_messages(session, room_id, profile_id=profile["id"])
        assert all(message.kind != "dice" for message in messages)


def test_public_check_still_uses_table_visibility() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "coc_check",
        {"kind": "skill", "skill": "spot_hidden", "intent": "investigate"},
    )
    assert result["ok"] is True

    with db_session() as session:
        events = list(
            session.scalars(
                select(Event).where(Event.room_id == room_id).order_by(Event.seq)
            ).all()
        )
        resolved = [event for event in events if event.type == "check.resolved"]
        assert resolved
        assert resolved[-1].visibility == "table"
