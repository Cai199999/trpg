from typing import Any

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.session import db_session
from app.rulesets.custom_d100.common import active_sheet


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


def _coc_room() -> tuple[int, dict]:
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
    return room_id, profile


def test_sanity_loss_triggers_bout_and_indefinite_insanity() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    first = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 6, "failure_loss": 6},
    )
    assert first["ok"] is True
    assert first["result"]["loss"] == 6
    assert first["result"]["madness"]["temporary"]["id"]
    with db_session() as db:
        sheet = active_sheet(service.repo.get_room_character(db, room_id))
        assert any("临时疯狂" in item for item in sheet.get("conditions") or [])

    second = _run_tool(
        service,
        room_id,
        "coc_sanity_check",
        {"kind": "sanity", "success_loss": 6, "failure_loss": 6},
    )
    assert second["ok"] is True
    assert second["result"]["madness"]["indefinite"]["id"]
    with db_session() as db:
        sheet = active_sheet(service.repo.get_room_character(db, room_id))
        assert any("长期疯狂" in item for item in sheet.get("conditions") or [])


def test_mythos_gain_lowers_san_max() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    result = _run_tool(
        service, room_id, "coc_mythos_gain", {"amount": 10, "source": "禁忌日记"}
    )
    assert result["ok"] is True
    assert result["result"]["after"] == 10
    assert result["result"]["max_san"] == 89
    with db_session() as db:
        sheet = active_sheet(service.repo.get_room_character(db, room_id))
        assert sheet["mythos"]["cthulhu_mythos"] == 10
        assert sheet["derived"]["max_san"] == 89
        assert sheet["derived"]["san"] <= 89

