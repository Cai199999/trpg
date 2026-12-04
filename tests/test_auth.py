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


def test_register_login_and_me(client: TestClient) -> None:
    created = _register(client, "one@example.com", "玩家一")
    assert created["token"]
    assert len(created["profiles"]) == 3

    me = client.get("/api/v1/auth/me", headers=_headers(created["token"]))
    assert me.status_code == 200
    assert me.json()["user"]["display_name"] == "玩家一"

    no_token = client.get("/api/v1/auth/me")
    assert no_token.status_code == 401

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "one@example.com", "password": "password123"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["id"] == created["user"]["id"]

    bad = client.post(
        "/api/v1/auth/login",
        json={"email": "one@example.com", "password": "wrong-password"},
    )
    assert bad.status_code == 401


def test_duplicate_email_is_rejected(client: TestClient) -> None:
    _register(client, "dup@example.com", "玩家一")
    duplicate = client.post(
        "/api/v1/auth/register",
        json={
            "email": "DUP@example.com",
            "password": "password123",
            "display_name": "玩家二",
        },
    )
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "EMAIL_ALREADY_REGISTERED"


def test_characters_are_isolated_between_real_accounts(client: TestClient) -> None:
    first = _register(client, "a@example.com", "A")
    second = _register(client, "b@example.com", "B")
    first_profile = first["profiles"][0]
    second_profile = second["profiles"][0]

    form = client.get(
        f"/api/v1/me/characters/form?profile_id={first_profile['id']}",
        headers=_headers(first["token"]),
    ).json()
    sheet = dict(form["base_sheet"])
    sheet["name"] = "A 的角色"
    created = client.post(
        "/api/v1/me/characters",
        headers=_headers(first["token"]),
        json={
            "profile_id": first_profile["id"],
            "name": "A 的角色",
            "sheet": sheet,
            "origin": "lobby",
        },
    )
    assert created.status_code == 200

    first_list = client.get(
        f"/api/v1/me/characters?profile_id={first_profile['id']}",
        headers=_headers(first["token"]),
    ).json()
    second_list = client.get(
        f"/api/v1/me/characters?profile_id={second_profile['id']}",
        headers=_headers(second["token"]),
    ).json()
    assert any(item["name"] == "A 的角色" for item in first_list["items"])
    assert all(item["name"] != "A 的角色" for item in second_list["items"])
