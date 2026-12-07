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
                select(ItemInstance)
                .where(ItemInstance.room_id == room_id)
                .order_by(ItemInstance.id)
            ).all()
        )


def test_create_personal_item_and_visibility() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "item_agent_create",
        {
            "item_type": "session_item",
            "recipient_profile_id": profile["id"],
            "name": "镇静剂",
            "description": "一支过期镇静剂。",
            "uses": 2,
        },
    )
    assert result["ok"] is True
    item = result["result"]["item"]
    assert item["container"] == "personal"
    assert item["owner_profile_id"] == profile["id"]
    assert item["uses_remaining"] == 2
    assert item["effects"] == []

    stored = _items(room_id)
    assert any(row.id == item["id"] for row in stored)

    view = service.list_items(room_id, profile["id"])
    assert any(row["id"] == item["id"] for row in view)

    events = service.get_events(room_id)
    types = [event["type"] for event in events]
    assert "item.created" in types
    assert "a2a.requested" in types
    assert "a2a.responded" in types
    created = next(event for event in events if event["type"] == "item.created")
    assert created["payload"]["item"]["name"] == "镇静剂"

    metrics = service.get_a2a_metrics(room_id, profile["id"])
    group = metrics["by_agent"]["story->item:story.item.create"]
    assert group["ok"] >= 1


def test_create_public_key_item() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "item_agent_create",
        {
            "item_type": "key_item",
            "node_id": "kn_01",
            "name": "守夜人的钥匙",
            "description": "一把黄铜钥匙。",
        },
    )
    assert result["ok"] is True
    item = result["result"]["item"]
    assert item["container"] == "public"
    assert item["owner_profile_id"] is None
    assert item["uses_remaining"] is None
    assert item["visibility"] == "public"

    view = service.list_items(room_id, profile["id"])
    assert any(row["id"] == item["id"] for row in view)


def test_key_item_requires_binding() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "item_agent_create",
        {"item_type": "key_item", "name": "无主钥匙"},
    )
    assert result["ok"] is False
    assert "OUT_OF_SCENE" in result["error"]
    assert _items(room_id) == []


def test_key_item_cannot_enter_personal_backpack() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])

    result = _run_tool(
        service,
        room_id,
        "item_agent_create",
        {
            "item_type": "key_item",
            "target_container": "personal",
            "node_id": "kn_01",
        },
    )
    assert result["ok"] is False
    assert "公共背包" in result["error"]
