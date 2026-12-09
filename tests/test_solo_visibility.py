from sqlalchemy import select

from fastapi.testclient import TestClient

from app.infrastructure.db.models import Event, Room
from app.infrastructure.db.session import db_session


def _register(client: TestClient, email: str, name: str) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": name},
    )
    assert response.status_code == 200, response.text
    account = response.json()
    account["profile"] = next(
        item for item in account["profiles"] if item["slot"] == "coc"
    )
    return account


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_two_players_can_share_a_parallel_scene(client: TestClient) -> None:
    host = _register(client, "squad-host@example.com", "房主")
    first = _register(client, "squad-a@example.com", "甲")
    second = _register(client, "squad-b@example.com", "乙")

    created = client.post(
        "/api/v1/rooms",
        headers=_headers(host["token"]),
        json={
            "profile_id": host["profile"]["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "william_harper"},
            "visibility": "public",
        },
    ).json()
    room_id = created["session_id"]
    for account, pregen in ((first, "ada_morrow"), (second, "lucas_fenn")):
        joined = client.post(
            f"/api/v1/rooms/{room_id}/join",
            headers=_headers(account["token"]),
            json={
                "profile_id": account["profile"]["id"],
                "character": {"source": "pregen", "id": pregen},
            },
        )
        assert joined.status_code == 200, joined.text
        ready = client.post(
            f"/api/v1/rooms/{room_id}/ready",
            headers=_headers(account["token"]),
            json={"profile_id": account["profile"]["id"], "ready": True},
        )
        assert ready.status_code == 200, ready.text
    started = client.post(
        f"/api/v1/rooms/{room_id}/start",
        headers=_headers(host["token"]),
        params={"profile_id": host["profile"]["id"]},
    )
    assert started.status_code == 200, started.text

    first_action = "我独自去地窖检查旧日记。"
    acted = client.post(
        f"/api/v1/rooms/{room_id}/actions",
        headers=_headers(first["token"]),
        params={"profile_id": first["profile"]["id"]},
        json={"text": first_action, "visibility": "solo"},
    )
    assert acted.status_code == 200, acted.text

    scenes = client.get(
        f"/api/v1/rooms/{room_id}/scenes",
        headers=_headers(second["token"]),
        params={"profile_id": second["profile"]["id"]},
    ).json()
    assert scenes
    scene_id = scenes[0]["scene_id"]

    joined_scene = client.post(
        f"/api/v1/rooms/{room_id}/scenes/{scene_id}/join",
        headers=_headers(second["token"]),
        params={"profile_id": second["profile"]["id"]},
    )
    assert joined_scene.status_code == 200, joined_scene.text

    second_action = "我也下到地窖，和甲一起查看另一面墙。"
    acted_second = client.post(
        f"/api/v1/rooms/{room_id}/actions",
        headers=_headers(second["token"]),
        params={"profile_id": second["profile"]["id"]},
        json={"text": second_action, "visibility": "solo"},
    )
    assert acted_second.status_code == 200, acted_second.text

    first_events = client.get(
        f"/api/v1/rooms/{room_id}/events",
        headers=_headers(first["token"]),
        params={"profile_id": first["profile"]["id"]},
    ).json()
    host_events = client.get(
        f"/api/v1/rooms/{room_id}/events",
        headers=_headers(host["token"]),
        params={"profile_id": host["profile"]["id"]},
    ).json()
    assert any(
        event["type"] == "action.declared"
        and event["payload"].get("text") == second_action
        for event in first_events
    )
    assert not any(
        event["type"] == "action.declared"
        and event["payload"].get("text") == second_action
        for event in host_events
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        scene = (room.state_json or {})["scene_states"][scene_id]
        assert scene["map"]["zones"]
        assert len(scene["map"]["tokens"]) == 2

    # 甲归队后，场景仍留给乙。
    rejoined = client.post(
        f"/api/v1/rooms/{room_id}/rejoin",
        headers=_headers(first["token"]),
        params={"profile_id": first["profile"]["id"]},
    )
    assert rejoined.status_code == 200, rejoined.text
    scenes_after = client.get(
        f"/api/v1/rooms/{room_id}/scenes",
        headers=_headers(second["token"]),
        params={"profile_id": second["profile"]["id"]},
    ).json()
    assert any(
        scene["scene_id"] == scene_id
        and any(
            member["profile_id"] == second["profile"]["id"]
            for member in scene["participants"]
        )
        for scene in scenes_after
    )


def test_solo_action_and_narration_are_hidden_from_other_players(
    client: TestClient,
) -> None:
    host = _register(client, "solo-host@example.com", "房主")
    other = _register(client, "solo-other@example.com", "同伴")

    created = client.post(
        "/api/v1/rooms",
        headers=_headers(host["token"]),
        json={
            "profile_id": host["profile"]["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "william_harper"},
            "visibility": "public",
        },
    ).json()
    room_id = created["session_id"]

    joined = client.post(
        f"/api/v1/rooms/{room_id}/join",
        headers=_headers(other["token"]),
        json={
            "profile_id": other["profile"]["id"],
            "character": {"source": "pregen", "id": "ada_morrow"},
        },
    )
    assert joined.status_code == 200, joined.text

    for account in (host, other):
        ready = client.post(
            f"/api/v1/rooms/{room_id}/ready",
            headers=_headers(account["token"]),
            json={"profile_id": account["profile"]["id"], "ready": True},
        )
        assert ready.status_code == 200, ready.text

    started = client.post(
        f"/api/v1/rooms/{room_id}/start",
        headers=_headers(host["token"]),
        params={"profile_id": host["profile"]["id"]},
    )
    assert started.status_code == 200, started.text

    with db_session() as session:
        room = session.get(Room, room_id)
        shared_node_before = dict(room.state_json or {}).get("current_node_id")

    action_text = "我独自绕到塔楼后面，检查有没有人跟踪。"
    acted = client.post(
        f"/api/v1/rooms/{room_id}/actions",
        headers=_headers(other["token"]),
        params={"profile_id": other["profile"]["id"]},
        json={"text": action_text, "visibility": "solo"},
    )
    assert acted.status_code == 200, acted.text

    other_view = acted.json()
    assert any(m.get("text") == action_text for m in other_view["messages"])
    assert not any(m.get("text") == action_text for m in started.json()["messages"])

    host_view = client.get(
        f"/api/v1/rooms/{room_id}",
        headers=_headers(host["token"]),
        params={"profile_id": host["profile"]["id"]},
    ).json()
    assert not any(m.get("text") == action_text for m in host_view["messages"])

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        # 单独行动不推进队伍共享节点。
        assert state["current_node_id"] == shared_node_before
        scene_id = state["scene_membership"][str(other["profile"]["id"])]
        scene = state["scene_states"][scene_id]
        solo = scene["state"]
        assert solo["current_node_id"] == shared_node_before
        solo_scene = scene["scene_id"]
        assert state["solo_positions"][str(other["profile"]["id"])] == solo_scene

    other_map = client.get(
        f"/api/v1/rooms/{room_id}",
        headers=_headers(other["token"]),
        params={"profile_id": other["profile"]["id"]},
    ).json()["map"]
    assert other_map["tokens"][0]["position"] == solo_scene

    # 队伍继续公开推进时，单独行动者仍停留在分头时的场景。
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_05"
        room.state_json = state
    other_map = client.get(
        f"/api/v1/rooms/{room_id}",
        headers=_headers(other["token"]),
        params={"profile_id": other["profile"]["id"]},
    ).json()["map"]
    assert other_map["tokens"][0]["position"] == solo_scene

    # 单独场景可以独立推进节点，而队伍共享节点保持不变。
    from app.application.game_service import GameService

    svc = GameService()
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        scene_id = state["scene_membership"][str(other["profile"]["id"])]
        shared_node = state["current_node_id"]
    for _ in range(2):
        with db_session() as session:
            room = session.get(Room, room_id)
            member_obj = next(
                item
                for item in svc.repo.list_members(session, room_id)
                if item.profile_id == other["profile"]["id"]
            )
            ruleset, pack = svc._resolve_room_ruleset(session, room)
            scene_state = dict(
                (room.state_json["scene_states"][scene_id])["state"]
            )
            ctx = svc._tool_context(
                session,
                room,
                member_obj,
                ruleset,
                pack,
                visibility=f"player:{other['profile']['id']}",
                state_override=scene_state,
                scene_id=scene_id,
            )
            svc.tools.execute(
                ctx, "resolve_node", {"node_id": "kn_01", "outcome": "success"}
            )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert state["current_node_id"] == shared_node
        scene_state = state["scene_states"][scene_id]["state"]
        assert scene_state["current_node_id"] != shared_node

    rejoined = client.post(
        f"/api/v1/rooms/{room_id}/rejoin",
        headers=_headers(other["token"]),
        params={"profile_id": other["profile"]["id"]},
    )
    assert rejoined.status_code == 200, rejoined.text
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        assert str(other["profile"]["id"]) not in (
            state.get("scene_membership") or {}
        )
        assert str(other["profile"]["id"]) not in (state.get("solo_positions") or {})
        assert scene_id not in (state.get("scene_states") or {})

    # 单独行动的检定与骰子也只对本人可见（若本回合确实触发了检定）。
    with db_session() as session:
        raw_checks = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id, Event.type == "check.resolved"
                )
            ).all()
        )
    if raw_checks:
        assert all(
            event.visibility == f"player:{other['profile']['id']}"
            for event in raw_checks
        )
        assert any(event["type"] == "check.resolved" for event in other_events)
        assert not any(event["type"] == "check.resolved" for event in host_events)
