from typing import Any

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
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


def _grant(service: GameService, room_id: int, name: str) -> dict:
    return _run_tool(
        service,
        room_id,
        "grant_item",
        {"item_type": "session_item", "name": name},
    )


def test_default_personal_capacity_is_five() -> None:
    assert settings.item_personal_capacity == 5


def test_personal_capacity_and_public_unlimited() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    first = None
    for index in range(5):
        granted = _grant(service, room_id, f"道具{index + 1}")
        assert granted["ok"] is True
        if first is None:
            first = granted

    payload = service.items_payload(room_id, profile["id"])
    assert payload["capacity"]["personal_used"] == 5
    assert payload["capacity"]["personal_limit"] == 5
    assert payload["capacity"]["public_limit"] is None

    third = _grant(service, room_id, "道具六")
    assert third["ok"] is False
    assert "个人背包已满" in third["error"]

    public = _run_tool(
        service,
        room_id,
        "grant_item",
        {
            "item_type": "key_item",
            "name": "公共道具",
            "node_id": "kn_01",
        },
    )
    assert public["ok"] is True

    service.discard_item(room_id, profile["id"], first["result"]["item"]["id"])
    after_discard = _grant(service, room_id, "道具三")
    assert after_discard["ok"] is True


def test_item_policy_is_defined_by_content_pack() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    loader = ContentPackLoader()
    assert loader.get("core_coc7e").item_policy["personal_capacity"] == 5
    assert loader.get("core_dnd5e_srd").item_policy["personal_capacity"] == 10
    assert loader.get("custom_lighthouse").item_policy["personal_capacity"] == 8
