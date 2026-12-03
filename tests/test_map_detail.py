from fastapi.testclient import TestClient


def _custom_profile(client: TestClient) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == "custom")


def test_zone_detail_uses_tags_time_and_clues(client: TestClient) -> None:
    profile = _custom_profile(client)
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["mystery", "investigation", "dark"],
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    room_id = created["session_id"]
    client.post(f"/api/v1/rooms/{room_id}/start")

    start = client.get(
        f"/api/v1/rooms/{room_id}/zones/start",
        params={"profile_id": profile["id"]},
    ).json()
    assert start["visible"] is True
    assert "悬疑" in start["detail"]
    assert "当前时间：0 分钟" in start["detail"]

    hidden = client.get(
        f"/api/v1/rooms/{room_id}/zones/clue",
        params={"profile_id": profile["id"]},
    ).json()
    assert hidden["visible"] is False
    assert "迷雾" in hidden["detail"]

    client.post(
        f"/api/v1/rooms/{room_id}/actions",
        json={"text": "我调查现场"},
    )
    clue = client.get(
        f"/api/v1/rooms/{room_id}/zones/clue",
        params={"profile_id": profile["id"]},
    ).json()
    assert clue["visible"] is True
    assert "当前时间：1 分钟" in clue["detail"]
    assert "线索" in clue["detail"]


def test_unknown_zone_returns_404(client: TestClient) -> None:
    profile = _custom_profile(client)
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "story_source": "generated",
            "tags": ["mystery"],
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()

    response = client.get(
        f"/api/v1/rooms/{created['session_id']}/zones/not_found",
        params={"profile_id": profile["id"]},
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "ZONE_NOT_FOUND"
