from typing import Any

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import ItemInstance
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


def _items(room_id: int) -> list[ItemInstance]:
    with db_session() as session:
        return list(
            session.scalars(
                select(ItemInstance).where(ItemInstance.room_id == room_id)
            ).all()
        )


def test_grant_personal_item_with_effects() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "grant_item",
        {
            "item_type": "session_item",
            "name": "急救包",
            "description": "还能用一次。",
            "uses": 1,
            "effects": [{"path": "derived.hp", "op": "add", "value_expr": "1d3"}],
            "source_type": "reward",
            "source_id": "test",
        },
    )
    assert result["ok"] is True
    item = result["result"]["item"]
    assert item["container"] == "personal"
    assert item["owner_profile_id"] == profile["id"]
    assert item["uses_remaining"] == 1
    assert item["effects"]
    assert "node_id" not in item

    stored = _items(room_id)
    assert any(row.id == item["id"] for row in stored)
    events = service.get_events(room_id)
    assert any(event["type"] == "item.created" for event in events)


def test_grant_public_key_item() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "grant_item",
        {
            "item_type": "key_item",
            "name": "旧钥匙",
            "description": "一把旧钥匙。",
            "node_id": "kn_01",
            "source_type": "engine",
        },
    )
    assert result["ok"] is True
    item = result["result"]["item"]
    assert item["container"] == "public"
    assert item["owner_profile_id"] is None
    assert item["uses_remaining"] is None
    assert item["visibility"] == "public"


def test_grant_key_item_requires_binding_and_no_effects() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    missing = _run_tool(
        service,
        room_id,
        "grant_item",
        {"item_type": "key_item", "name": "无主钥匙"},
    )
    assert missing["ok"] is False
    assert "绑定" in missing["error"]

    with_effects = _run_tool(
        service,
        room_id,
        "grant_item",
        {
            "item_type": "key_item",
            "name": "带属性钥匙",
            "node_id": "kn_01",
            "effects": [{"path": "derived.san", "op": "add", "value": 1}],
        },
    )
    assert with_effects["ok"] is False
    assert "不能带属性" in with_effects["error"]
    assert _items(room_id) == []


def test_grant_key_item_cannot_enter_personal() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "grant_item",
        {
            "item_type": "key_item",
            "target_container": "personal",
            "name": "放错背包的钥匙",
            "node_id": "kn_01",
        },
    )
    assert result["ok"] is False
    assert "公共背包" in result["error"]
