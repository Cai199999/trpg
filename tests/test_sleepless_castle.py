from fastapi.testclient import TestClient


def _coc_profile(client: TestClient) -> dict:
    return next(
        item
        for item in client.get("/api/v1/me/profiles").json()["items"]
        if item["slot"] == "coc"
    )


def _create_room(client: TestClient, **overrides) -> dict:
    profile = _coc_profile(client)
    payload = {
        "profile_id": profile["id"],
        "ruleset_id": "coc7e",
        "content_pack_id": "core_coc7e",
        "module_id": "the_sleepless_castle",
        **overrides,
    }
    response = client.post("/api/v1/rooms", json=payload)
    assert response.status_code == 200, response.text
    return response.json()


def test_lobby_lists_sleepless_castle_with_four_scoped_pregens(
    client: TestClient,
) -> None:
    profile = _coc_profile(client)
    lobby = client.get("/api/v1/me/lobby", params={"profile_id": profile["id"]}).json()[
        "lobby"
    ]
    presets = {item["id"]: item for item in lobby["official_presets"]}
    new = presets["the_sleepless_castle"]
    assert new["players"]["max"] == 4
    assert new["players"]["recommended"] == 4
    pregen_ids = [item["id"] for item in new["pregens"]]
    assert pregen_ids == [
        "william_harper",
        "ada_morrow",
        "lucas_fenn",
        "mara_voss",
    ]
    # 私家侦探只出现在新故事里，不污染第十三声钟。
    old_ids = [item["id"] for item in presets["the_thirteenth_bell"]["pregens"]]
    assert "william_harper" not in old_ids


def test_sleepless_castle_uses_william_and_keeps_player_points(
    client: TestClient,
) -> None:
    created = _create_room(
        client, character={"source": "pregen", "id": "william_harper"}
    )
    character = created["character"]
    assert character["name"] == "威廉·哈珀"
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = (
        ContentPackLoader().get("core_coc7e", "1.0.0").pregens["william_harper"].sheet
    )
    assert sheet["occupation"] == "私家侦探"
    assert character["attributes"] == {
        "str": 40,
        "con": 45,
        "siz": 50,
        "dex": 55,
        "app": 50,
        "int": 70,
        "pow": 45,
        "edu": 65,
    }
    skills = character["skills"]
    assert skills["spot_hidden"] == 80
    assert skills["psychology"] == 80
    assert skills["library_use"] == 80
    assert skills["persuade"] == 51
    assert skills["stealth"] == 50
    assert skills["disguise"] == 50


def test_sleepless_castle_defaults_to_its_own_pregen(client: TestClient) -> None:
    created = _create_room(client)
    assert created["character"]["name"] == "威廉·哈珀"


def test_pregen_cannot_cross_module(client: TestClient) -> None:
    profile = _coc_profile(client)
    response = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "william_harper"},
        },
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "CHARACTER_NOT_FOUND"


def test_sleepless_castle_public_premise_does_not_spoil_detective() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    module = pack.module("the_sleepless_castle").data
    premise = module["premise"]
    assert "威廉" not in premise
    assert "私家侦探" not in premise
    assert "源头" in module["gm_truth"]
    william = pack.pregens["william_harper"].sheet
    assert "卢卡斯" in william["background"]["personal_description"]
    assert "恶灵" not in william["secret_line"]
    assert "源头" not in william["secret_line"]


def test_sleepless_castle_pregens_are_connected() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    backgrounds = {
        pid: pack.pregens[pid].sheet["background"]["personal_description"]
        for pid in ("william_harper", "ada_morrow", "lucas_fenn", "mara_voss")
    }
    assert "卢卡斯" in backgrounds["william_harper"]
    assert "威廉" in backgrounds["ada_morrow"]
    assert "维尔太太" in backgrounds["lucas_fenn"]
    assert "维尔太太" in backgrounds["mara_voss"]


def test_story_instance_keeps_question_at_end() -> None:
    from app.application.story_service import StoryService

    instance = StoryService().instantiate(
        {"id": "demo", "opening": "门开着。你们准备先查哪里？"}, seed=3
    )
    assert instance["opening"].endswith("？")
    assert "本局细节" in instance["opening"]
