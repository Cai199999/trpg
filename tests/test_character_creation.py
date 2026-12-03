from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.infrastructure.db.models import CharacterRevision
from app.infrastructure.db.session import db_session


def _profiles(client: TestClient) -> dict[str, dict]:
    items = client.get("/api/v1/me/profiles").json()["items"]
    return {profile["slot"]: profile for profile in items}


def _form(client: TestClient, profile: dict) -> dict:
    response = client.get(
        "/api/v1/me/characters/form", params={"profile_id": profile["id"]}
    )
    assert response.status_code == 200
    return response.json()


def test_character_forms_differ_by_ruleset(client: TestClient) -> None:
    profiles = _profiles(client)

    coc = _form(client, profiles["coc"])
    dnd = _form(client, profiles["dnd"])
    custom = _form(client, profiles["custom"])

    coc_paths = {
        field["path"]
        for section in coc["form"]["sections"]
        for field in section["fields"]
    }
    dnd_paths = {
        field["path"]
        for section in dnd["form"]["sections"]
        for field in section["fields"]
    }
    custom_paths = {
        field["path"]
        for section in custom["form"]["sections"]
        for field in section["fields"]
    }

    assert "characteristics.str" in coc_paths
    assert "skills.spot_hidden" in coc_paths
    assert "abilities.str" in dnd_paths
    assert "skills.stealth" in dnd_paths
    assert "attributes.str" in custom_paths
    assert "characteristics.str" not in dnd_paths
    assert "abilities.str" not in coc_paths

    assert coc["ruleset"]["id"] == "coc7e"
    assert dnd["ruleset"]["id"] == "dnd5e_srd"
    assert custom["ruleset"]["id"] == "custom_d100"


def test_create_character_saves_sheet_and_revision(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    sheet = coc["default_sheet"]
    sheet["name"] = "测试调查员"
    sheet["background"]["personal_description"] = "一名追查钟声的记者。"

    response = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profiles["coc"]["id"],
            "name": "测试调查员",
            "sheet": sheet,
        },
    )

    assert response.status_code == 200
    created = response.json()
    assert created["name"] == "测试调查员"
    assert created["ruleset_id"] == "coc7e"

    listed = client.get(
        "/api/v1/me/characters", params={"profile_id": profiles["coc"]["id"]}
    ).json()["items"]
    assert any(item["id"] == created["id"] for item in listed)

    with db_session() as session:
        revisions = session.scalar(
            select(func.count(CharacterRevision.id)).where(
                CharacterRevision.character_id == created["id"]
            )
        )
    assert revisions == 1


def test_invalid_character_is_rejected(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    sheet = coc["default_sheet"]
    sheet["characteristics"]["str"] = 0

    response = client.post(
        "/api/v1/me/characters",
        json={"profile_id": profiles["coc"]["id"], "sheet": sheet},
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "CHARACTER_SCHEMA_INVALID"


def test_import_character_checks_ruleset(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    sheet = coc["default_sheet"]
    sheet["name"] = "导入调查员"
    payload = {
        "profile_id": profiles["coc"]["id"],
        "character": {
            "name": "导入调查员",
            "sheet": sheet,
            "ruleset": {"id": "coc7e", "version": "1.0"},
        },
    }

    imported = client.post("/api/v1/me/characters/import", json=payload)
    assert imported.status_code == 200
    assert imported.json()["name"] == "导入调查员"

    payload["profile_id"] = profiles["dnd"]["id"]
    mismatch = client.post("/api/v1/me/characters/import", json=payload)
    assert mismatch.status_code == 422
    assert mismatch.json()["error"]["code"] == "CHARACTER_RULESET_MISMATCH"


def test_character_agent_multi_turn_returns_sheet(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    first_message = {"role": "user", "content": "我想扮演一个叫艾琳，调查钟楼的记者。"}

    first = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profiles["coc"]["id"],
            "messages": [first_message],
            "draft": coc["default_sheet"],
        },
    ).json()
    assert first["agent"] == "character_agent"
    assert first["ready"] is False
    assert first["sheet"]["name"] == "艾琳"

    second = client.post(
        "/api/v1/me/characters/chat",
        json={
            "profile_id": profiles["coc"]["id"],
            "messages": [
                first_message,
                {"role": "assistant", "content": first["reply"]},
                {"role": "user", "content": "我更偏向调查，背景是追查失踪的守塔人。"},
            ],
            "draft": first["sheet"],
        },
    ).json()

    assert second["ready"] is True
    assert "调查" in second["sheet"]["background"]["personal_description"]
    assert second["ruleset"]["id"] == "coc7e"
