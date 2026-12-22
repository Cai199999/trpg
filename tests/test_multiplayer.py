from fastapi.testclient import TestClient
from sqlalchemy import select

from app.infrastructure.db.models import Profile, Room
from app.infrastructure.db.repositories.lobby import LobbyRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from support import inline_character


def _profiles(client: TestClient) -> dict[str, dict]:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return {profile["slot"]: profile for profile in items}


def _second_profile() -> int:
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "test2")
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


def _create_custom_room(client: TestClient) -> tuple[int, dict, int]:
    profiles = _profiles(client)
    host = profiles["custom"]
    from app.infrastructure.content.loader import ContentPackLoader

    host_sheet = (
        ContentPackLoader().get("custom_lighthouse").pregens["reporter"].sheet
    )
    host_sheet = dict(host_sheet)
    host_sheet["name"] = "房主调查员"
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": host["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["urban_legend", "investigation", "dark"],
            "character": {"source": "inline", "sheet": host_sheet},
        },
    ).json()
    return created["session_id"], host, _second_profile()


def test_join_ready_start_and_per_member_actions(client: TestClient) -> None:
    room_id, host, second = _create_custom_room(client)

    joined = client.post(
        f"/api/v1/rooms/{room_id}/join",
        json={
            "profile_id": second,
            "character": inline_character(),
        },
    )
    assert joined.status_code == 200
    joined_view = joined.json()
    assert len(joined_view["members"]) == 2
    assert joined_view["current_member_id"] == next(
        member["member_id"]
        for member in joined_view["members"]
        if member["profile_id"] == second
    )

    # 刷新后重复点击“进入”应按幂等处理：回到同一个房间，不新增成员。
    duplicate = client.post(
        f"/api/v1/rooms/{room_id}/join", json={"profile_id": second}
    )
    assert duplicate.status_code == 200
    assert len(duplicate.json()["members"]) == 2
    assert duplicate.json()["current_member_id"] == joined_view["current_member_id"]

    # 大厅列表必须标记已加入，前端刷新后显示“进入”而不是“加入”。
    with db_session() as session:
        rooms = LobbyRepository().list_open_rooms(
            session, "custom_d100", profile_id=second
        )
    listed = next(room for room in rooms if room["id"] == room_id)
    assert listed["joined"] is True

    not_ready = client.post(
        f"/api/v1/rooms/{room_id}/start", params={"profile_id": host["id"]}
    )
    assert not_ready.status_code == 409
    assert not_ready.json()["error"]["code"] == "READY_REQUIRED"

    ready = client.post(
        f"/api/v1/rooms/{room_id}/ready",
        json={"profile_id": second, "ready": True},
    )
    assert ready.status_code == 200
    ready_members = {member["profile_id"]: member for member in ready.json()["members"]}
    assert ready_members[second]["ready"] is True
    # 房主进入时默认未准备；其他玩家准备后房主可以点击开始（开始视为房主准备确认）。
    assert ready_members[host["id"]]["ready"] is False

    started = client.post(
        f"/api/v1/rooms/{room_id}/start", params={"profile_id": host["id"]}
    )
    assert started.status_code == 200
    assert started.json()["status"] == "playing"

    # 自由行动顺序：房主先行动，玩家二随后。
    acted_host = client.post(
        f"/api/v1/rooms/{room_id}/actions",
        params={"profile_id": host["id"]},
        json={"text": "我先查看地下室的铁门"},
    )
    assert acted_host.status_code == 200

    acted = client.post(
        f"/api/v1/rooms/{room_id}/actions",
        params={"profile_id": second},
        json={"text": "我撬开地下室铁门"},
    )
    assert acted.status_code == 200
    acted_view = acted.json()
    assert acted_view["current_member_id"] != started.json()["current_member_id"]
    assert any(member["profile_id"] == second for member in acted_view["members"])

    events = client.get(f"/api/v1/sessions/{room_id}/events").json()
    action_events = [event for event in events if event["type"] == "action.declared"]
    assert action_events[-1]["payload"]["author_name"] == "玩家二"


def test_member_can_change_room_character_while_waiting(
    client: TestClient,
) -> None:
    room_id, host, second = _create_custom_room(client)
    client.post(f"/api/v1/rooms/{room_id}/join", json={"profile_id": second})

    changed = client.put(
        f"/api/v1/rooms/{room_id}/character",
        json={
            "profile_id": second,
            "character": inline_character(),
        },
    )

    assert changed.status_code == 200
    assert changed.json()["character"]["name"] == "记者"


def test_non_host_cannot_start_or_pause(client: TestClient) -> None:
    room_id, host, second = _create_custom_room(client)
    client.post(f"/api/v1/rooms/{room_id}/join", json={"profile_id": second})
    client.post(
        f"/api/v1/rooms/{room_id}/ready",
        json={"profile_id": second, "ready": True},
    )

    response = client.post(
        f"/api/v1/rooms/{room_id}/start", params={"profile_id": second}
    )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "NOT_HOST"


def test_pause_resume_and_cancel(client: TestClient) -> None:
    room_id, host, second = _create_custom_room(client)
    client.post(
        f"/api/v1/rooms/{room_id}/join",
        json={"profile_id": second, "character": inline_character()},
    )
    client.post(
        f"/api/v1/rooms/{room_id}/ready",
        json={"profile_id": second, "ready": True},
    )
    client.post(f"/api/v1/rooms/{room_id}/start", params={"profile_id": host["id"]})

    paused = client.post(
        f"/api/v1/rooms/{room_id}/pause", params={"profile_id": host["id"]}
    )
    assert paused.status_code == 200
    assert paused.json()["status"] == "paused"

    blocked = client.post(
        f"/api/v1/rooms/{room_id}/actions",
        params={"profile_id": host["id"]},
        json={"text": "我继续调查"},
    )
    assert blocked.status_code == 409

    resumed = client.post(
        f"/api/v1/rooms/{room_id}/resume", params={"profile_id": host["id"]}
    )
    assert resumed.json()["status"] == "playing"

    ended = client.post(
        f"/api/v1/rooms/{room_id}/end", params={"profile_id": host["id"]}
    )
    assert ended.json()["status"] == "ended"


def test_player_events_exclude_dm_channel_and_reconnect(client: TestClient) -> None:
    room_id, host, second = _create_custom_room(client)
    client.post(f"/api/v1/rooms/{room_id}/join", json={"profile_id": second})
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        GameRepository().append_event(
            session,
            room,
            "narrative.completed",
            "dm",
            "dm",
            "ai",
            None,
            {"text": "DM 秘密：地下室里有第三个人。"},
        )

    visible = client.get(
        f"/api/v1/rooms/{room_id}/events",
        params={"profile_id": host["id"]},
    ).json()
    assert all(event["channel"] != "dm" for event in visible)
    assert all("DM 秘密" not in str(event.get("payload", {})) for event in visible)

    debug = client.get(f"/api/v1/sessions/{room_id}/events").json()
    assert any(event["channel"] == "dm" for event in debug)

    reconnected = client.post(
        f"/api/v1/rooms/{room_id}/reconnect",
        json={"profile_id": host["id"]},
    ).json()
    assert reconnected["last_seq"] >= 1
    assert reconnected["view"]["session_id"] == room_id


def test_websocket_pushes_new_visible_events(client: TestClient) -> None:
    room_id, host, second = _create_custom_room(client)
    client.post(
        f"/api/v1/rooms/{room_id}/join",
        json={"profile_id": second, "character": inline_character()},
    )
    client.post(
        f"/api/v1/rooms/{room_id}/ready",
        json={"profile_id": second, "ready": True},
    )
    started = client.post(
        f"/api/v1/rooms/{room_id}/start", params={"profile_id": host["id"]}
    )
    assert started.status_code == 200
    last_seq = client.get(f"/api/v1/sessions/{room_id}/events").json()[-1]["seq"]

    with client.websocket_connect(
        f"/ws/rooms/{room_id}?profile_id={host['id']}&last_seq={last_seq}"
    ) as websocket:
        acted = client.post(
            f"/api/v1/rooms/{room_id}/actions",
            params={"profile_id": host["id"]},
            json={"text": "我四处看看"},
        )
        assert acted.status_code == 200
        message = websocket.receive_json()

    assert message["kind"] == "event"
    assert message["seq"] > last_seq
    assert message["channel"] != "dm"
