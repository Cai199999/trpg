from fastapi.testclient import TestClient


def _profile(client: TestClient, slot: str) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == slot)


def test_ai_member_tokens_are_unique_and_follow_team_position(
    client: TestClient,
) -> None:
    coc = _profile(client, "coc")
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_sleepless_castle",
            "character": {"source": "pregen", "id": "william_harper"},
        },
    ).json()
    room_id = created["session_id"]
    added = client.post(
        f"/api/v1/rooms/{room_id}/ai-members",
        json={
            "profile_id": coc["id"],
            "character": {"source": "pregen", "id": "ada_morrow"},
        },
    )
    assert added.status_code == 200
    client.post(f"/api/v1/rooms/{room_id}/start?profile_id={coc['id']}")

    # Mock 剧本 kn_01 会调用 move_token(player -> hall)。
    acted = client.post(
        f"/api/v1/rooms/{room_id}/actions?profile_id={coc['id']}",
        json={"text": "我检查门厅的湿脚印"},
    )
    assert acted.status_code == 200

    view = client.get(
        f"/api/v1/rooms/{room_id}", params={"profile_id": coc["id"]}
    ).json()
    tokens = view["map"]["tokens"]
    ids = [token["id"] for token in tokens]
    assert len(ids) == len(set(ids)), ids
    player_positions = {
        token["position"] for token in tokens if token["kind"] == "player"
    }
    assert player_positions == {"hall"}, tokens
