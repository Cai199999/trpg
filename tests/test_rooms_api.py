import json

from fastapi.testclient import TestClient


def _profile(client: TestClient, slot: str) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == slot)


def test_create_coc_room_via_api(client: TestClient) -> None:
    coc = _profile(client, "coc")

    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "reporter"},
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ruleset"]["id"] == "coc7e"
    assert body["ruleset"]["version"] == "1.0"
    assert body["module"]["id"] == "the_thirteenth_bell"
    assert body["character_panel"]["template"] == "coc7e.v1"


def test_custom_room_defaults_to_v2_via_api(client: TestClient) -> None:
    custom = _profile(client, "custom")

    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": custom["id"],
            "ruleset_id": "custom_d100",
            "content_pack_id": "custom_lighthouse",
            "module_id": "lighthouse_30",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["ruleset"]["version"] == "2.0"
    assert body["ruleset"]["engine_key"] == "custom_d100_v2"


def test_content_packs_catalog_and_module_summary(client: TestClient) -> None:
    items = client.get("/api/v1/content-packs").json()["items"]
    ids = {pack["id"] for pack in items}
    assert {"custom_lighthouse", "core_coc7e", "core_dnd5e_srd"} <= ids

    coc_items = client.get(
        "/api/v1/content-packs", params={"ruleset_id": "coc7e"}
    ).json()["items"]
    assert [pack["id"] for pack in coc_items] == ["core_coc7e"]
    assert coc_items[0]["license"]["compatibility_notice"]

    summary = client.get(
        "/api/v1/content-packs/core_coc7e/1.0.0/modules/the_thirteenth_bell"
    ).json()
    assert summary["title"] == "第十三声钟"
    assert summary["premise"]
    assert "secret" not in json.dumps(summary, ensure_ascii=False)


def test_unknown_module_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/content-packs/core_coc7e/1.0.0/modules/not_found")

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "MODULE_NOT_FOUND"


def test_preset_room_ignores_user_tags(client: TestClient) -> None:
    coc = _profile(client, "coc")
    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "reporter"},
            "tags": ["宇宙恐怖", "调查"],
        },
    )
    assert response.status_code == 200
    body = response.json()["state"]
    # 预设局保留标签用于匹配/筛选，但不进入故事上下文。
    assert body["tags"] == ["宇宙恐怖", "调查"]
    assert body["story_tags"] == []
