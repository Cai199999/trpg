import uuid

import pytest

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.warehouse_service import WarehouseService
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.repository import GameRepository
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


def _warehouse_item(profile_id: int, container: str = "warehouse") -> int:
    with db_session() as session:
        repo = GameRepository()
        user = repo.get_or_create_demo_user(session)
        item = repo.create_warehouse_item(
            session,
            user.id,
            profile_id=profile_id,
            name=f"账号道具-{uuid.uuid4().hex[:6]}",
            description="",
            uses_remaining=1,
            effects=[],
            source="test",
            container=container,
        )
        return item.id


def test_move_between_warehouse_and_account_backpack(monkeypatch) -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    service = WarehouseService()
    monkeypatch.setattr(
        service,
        "_capacity",
        lambda profile, key, default: (
            1 if key == "account_capacity" else default
        ),
    )
    first = _warehouse_item(profile["id"])
    second = _warehouse_item(profile["id"])

    moved = service.move_to_backpack(first, profile["id"])
    assert moved["container"] == "backpack"
    assert any(item["id"] == first for item in service.list_backpack(profile["id"]))
    assert all(item["id"] != first for item in service.list_items(profile["id"]))

    with pytest.raises(GameError) as exc:
        service.move_to_backpack(second, profile["id"])
    assert "账号背包已满" in str(exc.value)

    back = service.move_to_warehouse(first, profile["id"])
    assert back["container"] == "warehouse"
    assert any(item["id"] == first for item in service.list_items(profile["id"]))


def test_delete_and_history() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    service = WarehouseService()
    item_id = _warehouse_item(profile["id"])
    service.move_to_backpack(item_id, profile["id"])
    assert any(
        event["action"] == "move_to_backpack" and event["item_id"] == item_id
        for event in service.history(profile["id"])
    )

    deleted = service.delete_item(item_id, "backpack", profile["id"])
    assert deleted["status"] == "deleted"
    assert all(item["id"] != item_id for item in service.list_backpack(profile["id"]))
    assert any(
        event["action"] == "delete" and event["item_id"] == item_id
        for event in service.history(profile["id"])
    )


def test_room_deposit_goes_to_account_backpack_and_returns() -> None:
    room_id, profile = _coc_room()
    game = GameService()
    game.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = game.repo.get_room(session, room_id)
        assert room is not None
        item = game.repo.create_item(
            session,
            room,
            owner_profile_id=profile["id"],
            container="personal",
            item_type="session_item",
            name="房间道具",
            description="",
            uses_remaining=1,
            effects=[],
            visibility="personal",
        )
        room_item_id = item.id

    warehouse = WarehouseService()
    deposited = warehouse.deposit(room_id, profile["id"], room_item_id)
    assert deposited["warehouse_item"]["container"] == "backpack"

    withdrawn = warehouse.withdraw(
        deposited["warehouse_item"]["id"], room_id, profile["id"]
    )
    assert withdrawn["item"]["name"] == "房间道具"
    # 房间 → 背包 → 房间，原仓库/背包条目被复用，不重复创建。
    assert withdrawn["warehouse_item"]["id"] == deposited["warehouse_item"]["id"]
