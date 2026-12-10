from fastapi.testclient import TestClient


def _profile(client: TestClient) -> dict:
    profiles = client.get("/api/v1/me/profiles").json()["items"]
    return next(profile for profile in profiles if profile["slot"] == "coc")


def test_narration_nouns_include_known_visible_entities(
    client: TestClient,
) -> None:
    coc = _profile(client)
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
    view = client.get(
        f"/api/v1/rooms/{created['session_id']}",
        params={"profile_id": coc["id"]},
    ).json()
    nouns = set(view["narration_nouns"])
    assert "威廉·哈珀" in nouns
    assert "堡门" in nouns
    # 未探索区域不进入高亮词表，避免提前泄露。
    assert "地窖" not in nouns
    assert any("怀表" in item for item in nouns)
