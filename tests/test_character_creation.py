import copy

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.infrastructure.db.models import Character, CharacterRevision
from app.infrastructure.db.repository import GameRepository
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


def test_character_create_is_idempotent(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    sheet = coc["default_sheet"]
    sheet["name"] = "幂等调查员"
    payload = {
        "profile_id": profiles["coc"]["id"],
        "name": "幂等调查员",
        "sheet": sheet,
    }

    first = client.post("/api/v1/me/characters", json=payload).json()
    second = client.post("/api/v1/me/characters", json=payload).json()

    assert first["id"] == second["id"]
    listed = client.get(
        "/api/v1/me/characters", params={"profile_id": profiles["coc"]["id"]}
    ).json()["items"]
    assert sum(1 for item in listed if item["name"] == "幂等调查员") == 1


def test_characters_are_isolated_between_modes(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    dnd = _form(client, profiles["dnd"])
    coc_sheet = coc["default_sheet"]
    coc_sheet["name"] = "跨模式调查员"
    dnd_sheet = dnd["default_sheet"]
    dnd_sheet["name"] = "跨模式冒险者"

    coc_created = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profiles["coc"]["id"],
            "name": "跨模式调查员",
            "sheet": coc_sheet,
        },
    ).json()
    dnd_created = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profiles["dnd"]["id"],
            "name": "跨模式冒险者",
            "sheet": dnd_sheet,
        },
    ).json()

    coc_items = client.get(
        "/api/v1/me/characters", params={"profile_id": profiles["coc"]["id"]}
    ).json()["items"]
    dnd_items = client.get(
        "/api/v1/me/characters", params={"profile_id": profiles["dnd"]["id"]}
    ).json()["items"]

    assert any(item["id"] == coc_created["id"] for item in coc_items)
    assert all(item["id"] != dnd_created["id"] for item in coc_items)
    assert any(item["id"] == dnd_created["id"] for item in dnd_items)
    assert all(item["id"] != coc_created["id"] for item in dnd_items)


def test_dedupe_removes_identical_characters(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    sheet = coc["default_sheet"]
    sheet["name"] = "重复角色"
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        for _ in range(2):
            session.add(
                Character(
                    owner_id=user.id,
                    profile_id=profiles["coc"]["id"],
                    ruleset_id="coc7e",
                    ruleset_version="1.0",
                    schema_version="1.0",
                    name="重复角色",
                    sheet_json=sheet,
                    status="active",
                    version=1,
                )
            )

    result = client.post(
        "/api/v1/me/characters/dedupe",
        params={"profile_id": profiles["coc"]["id"]},
    ).json()

    assert len(result["deleted_ids"]) >= 1
    listed = client.get(
        "/api/v1/me/characters", params={"profile_id": profiles["coc"]["id"]}
    ).json()["items"]
    assert sum(1 for item in listed if item["name"] == "重复角色") == 1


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


def test_coc_gender_field_is_optional(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    meta = next(
        section for section in coc["form"]["sections"] if section["id"] == "meta"
    )
    gender = next(field for field in meta["fields"] if field["id"] == "gender")

    assert "可选" in gender["label"]
    assert gender["kind"] == "select"
    assert any(option["value"] == "" for option in gender["options"])


def test_freeform_occupation_keeps_real_label() -> None:
    from app.domain.coc_skills import resolve_occupation

    occupation = resolve_occupation("牧羊人")

    assert occupation["key"] == "freeform"
    assert occupation["label"] == "牧羊人"
    assert occupation["formula"] == "edu4"
    assert "spot_hidden" in occupation["skills"]


def test_update_character_in_place(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _form(client, profiles["coc"])
    sheet = copy.deepcopy(coc["default_sheet"])
    sheet["name"] = "旧名"
    sheet["occupation"] = "牧羊人"
    created = client.post(
        "/api/v1/me/characters",
        json={
            "profile_id": profiles["coc"]["id"],
            "name": "旧名",
            "sheet": sheet,
        },
    ).json()

    updated = copy.deepcopy(sheet)
    updated["name"] = "新名"
    updated["background"] = {"personal_description": "更新后的背景。"}
    response = client.put(
        f"/api/v1/me/characters/{created['id']}",
        json={
            "profile_id": profiles["coc"]["id"],
            "name": "新名",
            "sheet": updated,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["name"] == "新名"
    assert body["version"] == 2

    detail = client.get(
        f"/api/v1/me/characters/{created['id']}",
        params={"profile_id": profiles["coc"]["id"]},
    ).json()
    assert detail["sheet"]["name"] == "新名"
    assert detail["sheet"]["background"]["personal_description"] == "更新后的背景。"
