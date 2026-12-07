import uuid

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.warehouse_service import WarehouseService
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


def _warehouse_item(profile_id: int, uses: int | None = 2) -> int:
    with db_session() as session:
        repo = GameRepository()
        user = repo.get_or_create_demo_user(session)
        item = repo.create_warehouse_item(
            session,
            user.id,
            profile_id=profile_id,
            name=f"仓库道具-{uuid.uuid4().hex[:6]}",
            description="",
            uses_remaining=uses,
            effects=[],
            source="test",
        )
        return item.id


def _warehouse_status(item_id: int) -> tuple[str, int | None]:
    with db_session() as session:
        repo = GameRepository()
        user = repo.get_or_create_demo_user(session)
        item = repo.get_warehouse_item(session, item_id, user.id)
        assert item is not None
        return item.status, item.uses_remaining


def test_withdraw_then_deposit_returns_same_warehouse_item() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    warehouse_id = _warehouse_item(profile["id"])
    warehouse = WarehouseService()

    withdrawn = warehouse.withdraw(warehouse_id, room_id, profile["id"])
    room_item_id = withdrawn["item"]["id"]
    assert withdrawn["item"]["container"] == "personal"
    assert _warehouse_status(warehouse_id)[0] == "in_room"

    deposited = warehouse.deposit(room_id, profile["id"], room_item_id)
    assert deposited["warehouse_item"]["id"] == warehouse_id
    assert _warehouse_status(warehouse_id)[0] == "active"
    with db_session() as session:
        item = service.repo.get_item(session, room_id, room_item_id)
        assert item is not None
        assert item.status == "transferred"


def test_room_end_returns_unused_warehouse_item() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    warehouse_id = _warehouse_item(profile["id"], uses=2)
    warehouse = WarehouseService()

    withdrawn = warehouse.withdraw(warehouse_id, room_id, profile["id"])
    service.use_item(room_id, profile["id"], withdrawn["item"]["id"])
    service.end(room_id, profile_id=profile["id"])

    status, uses = _warehouse_status(warehouse_id)
    assert status == "active"
    assert uses == 1
    events = service.get_events(room_id)
    assert any(event["type"] == "warehouse.returned" for event in events)


def test_room_end_deletes_consumed_warehouse_item() -> None:
    room_id, profile = _coc_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    warehouse_id = _warehouse_item(profile["id"], uses=1)
    warehouse = WarehouseService()

    withdrawn = warehouse.withdraw(warehouse_id, room_id, profile["id"])
    service.use_item(room_id, profile["id"], withdrawn["item"]["id"])
    service.end(room_id, profile_id=profile["id"])

    status, _ = _warehouse_status(warehouse_id)
    assert status == "deleted"
    events = service.get_events(room_id)
    assert any(event["type"] == "warehouse.consumed" for event in events)
