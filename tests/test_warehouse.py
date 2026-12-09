import uuid

from fastapi.testclient import TestClient

from app.application.profile_service import ProfileService
from app.application.warehouse_service import WarehouseService
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _profile(slot: str = "coc") -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == slot
    )


def _seed(profile_id: int | None = None) -> tuple[str, str]:
    marker = uuid.uuid4().hex[:8]
    key_name = f"旧钥匙-{marker}"
    note_name = f"研究笔记-{marker}"
    profile = _profile() if profile_id is None else {"id": profile_id}
    with db_session() as session:
        repo = GameRepository()
        user = repo.get_or_create_demo_user(session)
        repo.create_warehouse_item(
            session,
            user.id,
            profile_id=profile["id"],
            name=key_name,
            description="一把黄铜钥匙",
            item_type="persistent_item",
            source="test",
        )
        repo.create_warehouse_item(
            session,
            user.id,
            profile_id=profile["id"],
            name=note_name,
            description="写满了旧神的名字",
            item_type="persistent_item",
            source="test",
        )
    return key_name, note_name


def test_warehouse_search_by_name_and_description() -> None:
    profile = _profile()
    key_name, note_name = _seed(profile["id"])
    service = WarehouseService()

    all_items = service.list_items(profile["id"])
    assert any(item["name"] == key_name for item in all_items)

    by_name = service.list_items(profile["id"], "钥匙")
    assert any(item["name"] == key_name for item in by_name)
    assert all(
        "钥匙" in item["name"] or "钥匙" in item["description"] for item in by_name
    )

    by_desc = service.list_items(profile["id"], "旧神")
    assert any(item["name"] == note_name for item in by_desc)


def test_warehouse_api_search(client: TestClient) -> None:
    profile = _profile()
    key_name, _ = _seed(profile["id"])
    marker = key_name.split("-")[-1]
    response = client.get(
        "/api/v1/me/warehouse",
        params={"q": marker, "profile_id": profile["id"]},
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert any(item["name"] == key_name for item in items)


def test_history_pagination_and_action_filter() -> None:
    profile = _profile()
    first_name, second_name = _seed(profile["id"])
    service = WarehouseService()
    items = {item["name"]: item["id"] for item in service.list_items(profile["id"])}
    service.move_to_backpack(items[first_name], profile["id"])
    service.move_to_backpack(items[second_name], profile["id"])

    page_one = service.history(profile["id"], limit=1, offset=0)
    page_two = service.history(profile["id"], limit=1, offset=1)
    assert len(page_one) == 1
    assert len(page_two) == 1
    assert page_one[0]["id"] != page_two[0]["id"]

    filtered = service.history(
        profile["id"], limit=10, action="move_to_backpack"
    )
    assert filtered
    assert all(item["action"] == "move_to_backpack" for item in filtered)


def test_warehouse_is_isolated_by_profile() -> None:
    coc = _profile("coc")
    dnd = _profile("dnd")
    coc_name, _ = _seed(coc["id"])
    dnd_name, _ = _seed(dnd["id"])
    service = WarehouseService()

    coc_items = service.list_items(coc["id"])
    dnd_items = service.list_items(dnd["id"])
    assert any(item["name"] == coc_name for item in coc_items)
    assert all(item["name"] != dnd_name for item in coc_items)
    assert any(item["name"] == dnd_name for item in dnd_items)
    assert all(item["name"] != coc_name for item in dnd_items)


def test_warehouse_history_api_pagination(client: TestClient) -> None:
    profile = _profile()
    first_name, second_name = _seed(profile["id"])
    service = WarehouseService()
    items = {item["name"]: item["id"] for item in service.list_items(profile["id"])}
    service.move_to_backpack(items[first_name], profile["id"])
    service.move_to_backpack(items[second_name], profile["id"])

    response = client.get(
        "/api/v1/me/warehouse/history",
        params={
            "profile_id": profile["id"],
            "limit": 1,
            "offset": 1,
            "action": "move_to_backpack",
        },
    )
    assert response.status_code == 200
    events = response.json()["items"]
    assert len(events) == 1
    assert events[0]["action"] == "move_to_backpack"
