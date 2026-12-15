import copy

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.infrastructure.db.models import ItemInstance, Profile, Room
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _profile(client: TestClient, slot: str) -> dict:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return next(item for item in items if item["slot"] == slot)


def _second_profile(client: TestClient) -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "test2"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="test2",
                family="custom",
                display_name="玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _coc_sheet(name: str = "自建调查员") -> dict:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader()
        .get("core_coc7e", "1.0.0")
        .pregens["reporter"]
        .sheet
    )
    sheet["name"] = name
    sheet.pop("_pregen_id", None)
    return sheet


def test_lobby_and_room_expose_preset_tier(client: TestClient) -> None:
    coc = _profile(client, "coc")
    lobby = client.get("/api/v1/me/lobby", params={"profile_id": coc["id"]}).json()[
        "lobby"
    ]
    presets = {item["id"]: item for item in lobby["official_presets"]}
    assert presets["the_sleepless_castle"]["preset_tier"] == "full"
    assert presets["the_thirteenth_bell"]["preset_tier"] == "semi"
    assert lobby["module"]["preset_tier"] == "semi"

    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "william_harper"},
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["module"]["preset_tier"] == "full"


def test_full_preset_locks_policy_and_accepts_other_preset_role(
    client: TestClient,
) -> None:
    """完全预设：其他预设角色可建房；中途加入/自带卡固定关闭。"""
    coc = _profile(client, "coc")
    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "ada_morrow"},
            "allow_late_join": True,
            "allow_custom_character": True,
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["character"]["name"] == "艾达·莫罗"
    room_id = body["session_id"]
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        assert room.allow_late_join is False
        assert room.allow_custom_character is False
        items = list(
            session.scalars(
                select(ItemInstance).where(ItemInstance.room_id == room_id)
            ).all()
        )
        assert items
        assert {item.source_type for item in items} == {"character_inventory"}


def test_full_preset_rejects_custom_character(client: TestClient) -> None:
    coc = _profile(client, "coc")
    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "inline", "sheet": _coc_sheet()},
        },
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "PRESET_CHARACTER_REQUIRED"


def test_semi_preset_allows_player_character_and_ready(client: TestClient) -> None:
    """半预设：故事预设，但允许玩家自建角色；准备阶段不再强制全员预设卡。"""
    coc = _profile(client, "coc")
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "inline", "sheet": _coc_sheet()},
            "allow_custom_character": True,
        },
    )
    assert created.status_code == 200, created.text
    room_id = created.json()["session_id"]
    assert created.json()["character"]["name"] == "自建调查员"
    assert created.json()["module"]["preset_tier"] == "semi"

    second = _second_profile(client)
    joined = client.post(
        f"/api/v1/rooms/{room_id}/join",
        json={
            "profile_id": second,
            "character": {"source": "pregen", "id": "reporter"},
        },
    )
    assert joined.status_code == 200, joined.text
    ready = client.post(
        f"/api/v1/rooms/{room_id}/ready",
        json={"profile_id": second, "ready": True},
    )
    assert ready.status_code == 200, ready.text
