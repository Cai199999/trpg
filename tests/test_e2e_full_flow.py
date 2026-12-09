from fastapi.testclient import TestClient


def _register(client: TestClient, email: str, name: str) -> dict:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": name},
    )
    assert response.status_code == 200
    return response.json()


def _headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_full_flow_register_room_play_retain(client: TestClient) -> None:
    account = _register(client, "e2e@example.com", "E2E 玩家")
    profile = next(item for item in account["profiles"] if item["slot"] == "custom")
    headers = _headers(account["token"])

    created = client.post(
        "/api/v1/rooms",
        headers=headers,
        json={
            "profile_id": profile["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "module_id": "lighthouse_30",
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    room_id = created["session_id"]
    assert created["status"] == "lobby"

    start = client.post(
        f"/api/v1/rooms/{room_id}/start?profile_id={profile['id']}",
        headers=headers,
    )
    assert start.status_code == 200
    assert start.json()["status"] == "playing"

    view = None
    for action in [
        "我撬开地下室铁门",
        "我调查守塔人的日志",
        "我点亮灯塔控制台",
        "我下到海蚀洞查看",
        "我熄灭灯塔，放走下面的东西",
    ]:
        view = client.post(
            f"/api/v1/rooms/{room_id}/actions",
            headers=headers,
            json={"text": action},
        ).json()
        if view.get("ended"):
            break
    assert view["ended"] is True
    assert view["ending"]

    retained = client.post(
        f"/api/v1/rooms/{room_id}/retain-character",
        headers=headers,
        json={"profile_id": profile["id"]},
    ).json()
    assert retained["origin"] == "retained"
    assert "retained" in retained["tags"]

    characters = client.get(
        f"/api/v1/me/characters?profile_id={profile['id']}", headers=headers
    ).json()["items"]
    saved = next(item for item in characters if item["id"] == retained["id"])
    assert saved["last_adventure"]["room_id"] == room_id
    assert saved["last_adventure"]["status"] == "ended"

    trace = client.get(
        f"/api/v1/rooms/{room_id}/agent-trace?profile_id={profile['id']}",
        headers=headers,
    ).json()["items"]
    types = {event["type"] for event in trace}
    assert "node.resolved" in types

    events = client.get(f"/api/v1/rooms/{room_id}/events", headers=headers).json()
    assert any(event["type"] == "ending.reached" for event in events)
    # 结局必须有一段明确的叙事，而不是只有底部红框摘要；
    # 结局叙事是收束，不再补“下一步做什么”的问句。
    ending_narrations = [
        event
        for event in events
        if event["type"] == "narrative.completed"
        and event["payload"].get("ending")
    ]
    assert ending_narrations
    ending_text = ending_narrations[-1]["payload"]["text"]
    assert ending_text.strip()
    assert not ending_text.rstrip().endswith(("？", "?"))
