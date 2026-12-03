from fastapi.testclient import TestClient


def _custom_profile(client: TestClient) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == "custom")


def test_match_reuses_matching_waiting_room(client: TestClient) -> None:
    profile = _custom_profile(client)
    payload = {"profile_id": profile["id"], "tags": ["灯塔", "雨夜"]}

    first = client.post("/api/v1/me/lobby/match", json=payload)
    second = client.post("/api/v1/me/lobby/match", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    first_body = first.json()
    second_body = second.json()
    assert first_body["created"] is True
    assert second_body["created"] is False
    assert second_body["matched"] is True
    assert first_body["room_id"] == second_body["room_id"]


def test_room_tags_are_visible_in_lobby(client: TestClient) -> None:
    profile = _custom_profile(client)
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "module_id": "lighthouse_30",
            "character": {"source": "pregen", "id": "reporter"},
            "tags": ["灯塔", "调查"],
        },
    ).json()

    lobby = client.get("/api/v1/me/lobby", params={"profile_id": profile["id"]}).json()[
        "lobby"
    ]

    room = next(item for item in lobby["rooms"] if item["id"] == created["session_id"])
    assert room["tags"] == ["灯塔", "调查"]
