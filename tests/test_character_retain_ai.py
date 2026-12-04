from fastapi.testclient import TestClient

from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session


def _profile(client: TestClient, slot: str = "custom") -> dict:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return next(item for item in items if item["slot"] == slot)


def _create_room(client: TestClient, profile_id: int) -> int:
    view = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile_id,
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "module_id": "lighthouse_30",
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    return view["session_id"]


def test_character_creation_records_origin(client: TestClient) -> None:
    profile = _profile(client)
    form = client.get(f"/api/v1/me/characters/form?profile_id={profile['id']}").json()
    sheet = dict(form["default_sheet"])
    sheet["name"] = "房间内新建"

    created = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profile["id"],
            "name": "房间内新建",
            "sheet": sheet,
            "origin": "room",
        },
    ).json()

    assert created["origin"] == "room"
    assert created["tags"] == []


def test_retain_character_after_game_and_lock_agent(client: TestClient) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])

    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        room.status = "ended"
        room.ended_at = room.updated_at

    retained = client.post(
        f"/api/v1/rooms/{room_id}/retain-character",
        json={"profile_id": profile["id"]},
    ).json()

    assert retained["origin"] == "retained"
    assert retained["retained"] is True
    assert "retained" in retained["tags"]

    locked = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profile["id"],
            "messages": [{"role": "user", "content": "帮我改一下背景"}],
            "draft": retained.get("sheet", {}),
            "character_id": retained["id"],
        },
    )
    assert locked.status_code == 409
    assert locked.json()["error"]["code"] == "CHARACTER_RETAINED_LOCKED"


def test_host_can_add_and_remove_ai_member_in_lobby(client: TestClient) -> None:
    profile = _profile(client)
    room_id = _create_room(client, profile["id"])

    added = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={"profile_id": profile["id"], "name": "AI 灯塔助手"},
    ).json()
    ai_members = [member for member in added["members"] if member["is_ai"]]
    assert len(ai_members) == 1
    assert ai_members[0]["display_name"] == "AI 灯塔助手"
    assert ai_members[0]["ready"] is True

    removed = client.delete(
        f"/api/v1/rooms/{room_id}/ai-members/{ai_members[0]['member_id']}"
        f"?profile_id={profile['id']}"
    ).json()
    assert all(not member["is_ai"] for member in removed["members"])
