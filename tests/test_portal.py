import json
import uuid

import httpx
from fastapi.testclient import TestClient

from app.domain.auth_context import current_user_id
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.portal import create_portal_app

SERVICE_URLS = {
    "coc": "http://coc.local",
    "dnd": "http://dnd.local",
    "custom": "http://custom.local",
}


def _transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        mode = request.url.host.split(".")[0]
        path = request.url.path
        profile = {
            "id": 100 + list(SERVICE_URLS).index(mode),
            "slot": mode,
            "family": mode,
            "display_name": f"{mode}-玩家",
        }
        if path == "/api/v1/me":
            return httpx.Response(
                200,
                json={
                    "user": {"id": 1, "display_name": "统一账号"},
                    "active_profile": profile,
                    "profiles": [profile],
                },
            )
        if path == "/api/v1/me/active-profile":
            body = json.loads(request.content or b"{}")
            return httpx.Response(
                200,
                json={
                    **profile,
                    "id": int(body.get("profile_id") or profile["id"]),
                },
            )
        if path == "/api/v1/me/characters":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": 1,
                            "name": f"{mode}-角色",
                            "last_adventure": {
                                "room_id": 7,
                                "title": f"{mode}-最近冒险",
                                "status": "ended",
                            },
                        }
                    ]
                },
            )
        if path.startswith("/api/v1/"):
            return httpx.Response(
                200,
                json={
                    "mode": mode,
                    "path": path,
                    "method": request.method,
                    "query": str(request.url.query),
                },
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def _client() -> TestClient:
    app = create_portal_app(service_urls=SERVICE_URLS, transport=_transport())
    return TestClient(app)


def _register(client: TestClient) -> tuple[dict, str]:
    email = f"portal-{uuid.uuid4().hex[:10]}@example.com"
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "password123", "display_name": "统一账号"},
    )
    assert response.status_code == 200, response.text
    return response.json(), email


def test_portal_login_returns_three_mode_profiles() -> None:
    with _client() as client:
        account, email = _register(client)
        assert account["token"]
        assert {profile["mode"] for profile in account["profiles"]} == {
            "coc",
            "dnd",
            "custom",
        }
        login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "password123"},
        )
        assert login.status_code == 200
        assert len(login.json()["profiles"]) == 3


def test_portal_me_and_active_mode() -> None:
    with _client() as client:
        account, _ = _register(client)
        headers = {"Authorization": f"Bearer {account['token']}"}

        me = client.get("/api/v1/me", headers=headers).json()
        assert len(me["profiles"]) == 3
        assert me["active_profile"]["slot"] == "coc"

        selected = client.post(
            "/api/v1/me/active-profile",
            headers=headers,
            json={"profile_id": 102, "mode": "custom"},
        ).json()
        assert selected["mode"] == "custom"
        assert selected["slot"] == "custom"
        assert selected["id"] == 102


def test_portal_proxies_by_x_mode() -> None:
    with _client() as client:
        account, _ = _register(client)
        headers = {
            "Authorization": f"Bearer {account['token']}",
            "X-Mode": "coc",
        }
        proxied = client.get("/api/v1/rooms?tag=x", headers=headers)
        assert proxied.status_code == 200
        body = proxied.json()
        assert body["mode"] == "coc"
        assert body["path"] == "/api/v1/rooms"
        assert "tag=x" in body["query"]

        missing = client.get(
            "/api/v1/rooms",
            headers={"Authorization": f"Bearer {account['token']}"},
        )
        assert missing.status_code == 400
        assert missing.json()["error"]["code"] == "MODE_REQUIRED"

        invalid = client.get(
            "/api/v1/rooms",
            headers={
                "Authorization": f"Bearer {account['token']}",
                "X-Mode": "nope",
            },
        )
        assert invalid.status_code == 400
        assert invalid.json()["error"]["code"] == "MODE_INVALID"


def test_portal_demo_returns_shared_token_and_profiles() -> None:
    with _client() as client:
        response = client.post("/api/v1/auth/demo")
        assert response.status_code == 200
        account = response.json()
        assert account["token"]
        assert len(account["profiles"]) == 3
        headers = {"Authorization": f"Bearer {account['token']}"}
        me = client.get("/api/v1/me", headers=headers)
        assert me.status_code == 200
        assert me.json()["user"]["public_id"] == "DEMO0001"


def test_portal_proxies_event_stream() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/me/characters/chat/stream":
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=(
                    b'event: delta\ndata: {"text": "hi"}\n\n'
                    b'event: done\ndata: {"reply": "hi"}\n\n'
                ),
            )
        return _transport().handle_request(request)

    app = create_portal_app(
        service_urls=SERVICE_URLS, transport=httpx.MockTransport(handler)
    )
    with TestClient(app) as client:
        account, _ = _register(client)
        headers = {
            "Authorization": f"Bearer {account['token']}",
            "X-Mode": "coc",
        }
        response = client.post(
            "/api/v1/me/characters/chat/stream",
            headers=headers,
            json={"profile_id": 100, "messages": []},
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert "event: delta" in response.text
        assert response.text.endswith("\n\n")


def test_portal_mode_summaries_include_characters_and_last_adventure() -> None:
    with _client() as client:
        account, _ = _register(client)
        headers = {"Authorization": f"Bearer {account['token']}"}
        response = client.get("/api/v1/portal/modes", headers=headers)
        assert response.status_code == 200
        items = response.json()["items"]
        assert {item["mode"] for item in items} == {"coc", "dnd", "custom"}
        for item in items:
            assert item["available"] is True
            assert item["profile"]["slot"] == item["mode"]
            assert item["character_count"] == 1
            assert item["last_adventure"]["title"].startswith(item["mode"])


def test_portal_mode_summaries_mark_unavailable_service() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        mode = request.url.host.split(".")[0]
        if request.url.path == "/api/v1/me" and mode == "dnd":
            return httpx.Response(503, json={"error": {"code": "DOWN"}})
        return _transport().handle_request(request)

    app = create_portal_app(
        service_urls=SERVICE_URLS, transport=httpx.MockTransport(handler)
    )
    with TestClient(app) as client:
        account, _ = _register(client)
        headers = {"Authorization": f"Bearer {account['token']}"}
        items = client.get("/api/v1/portal/modes", headers=headers).json()["items"]
        by_mode = {item["mode"]: item for item in items}
        assert by_mode["dnd"]["available"] is False
        assert by_mode["coc"]["available"] is True


def test_mode_service_creates_local_mirror_for_shared_uid() -> None:
    shared_uid = 900123
    context = current_user_id.set(shared_uid)
    try:
        with db_session() as session:
            user = GameRepository().get_or_create_demo_user(session)
            assert user.id == shared_uid
            assert user.public_id.startswith("U")
    finally:
        current_user_id.reset(context)
