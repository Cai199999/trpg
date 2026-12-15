from datetime import timedelta

from fastapi.testclient import TestClient

from app.infrastructure.db.models import Room, utcnow
from app.infrastructure.db.session import db_session


def _profiles(client: TestClient) -> list[dict]:
    return client.get("/api/v1/me/profiles").json()["items"]


def _by_slot(profiles: list[dict], slot: str) -> dict:
    return next(profile for profile in profiles if profile["slot"] == slot)


def test_me_returns_three_profiles(client: TestClient) -> None:
    body = client.get("/api/v1/me").json()

    assert body["user"]["public_id"] == "DEMO0001"
    assert {profile["slot"] for profile in body["profiles"]} == {
        "coc",
        "dnd",
        "custom",
    }
    assert body["active_profile"]["slot"] in {"coc", "dnd", "custom"}


def test_active_profile_switch_and_header_override(client: TestClient) -> None:
    profiles = _profiles(client)
    coc = _by_slot(profiles, "coc")
    dnd = _by_slot(profiles, "dnd")
    custom = _by_slot(profiles, "custom")

    switched = client.post(
        "/api/v1/me/active-profile", json={"profile_id": coc["id"]}
    ).json()
    assert switched["slot"] == "coc"
    assert client.get("/api/v1/me").json()["active_profile"]["id"] == coc["id"]

    # 请求头优先于账号默认档案。
    override = client.get("/api/v1/me", headers={"X-Profile-Id": str(dnd["id"])}).json()
    assert override["active_profile"]["id"] == dnd["id"]

    client.post("/api/v1/me/active-profile", json={"profile_id": custom["id"]})


def test_profile_can_be_renamed(client: TestClient) -> None:
    profiles = _profiles(client)
    dnd = _by_slot(profiles, "dnd")

    updated = client.patch(
        f"/api/v1/profiles/{dnd['id']}",
        json={"display_name": "我的 DnD 档案", "preferences": {"theme": "dark"}},
    ).json()

    assert updated["display_name"] == "我的 DnD 档案"
    assert updated["preferences"] == {"theme": "dark"}

    # 还原，避免影响其他用例。
    client.patch(f"/api/v1/profiles/{dnd['id']}", json={"display_name": "DnD 档案"})


def test_ruleset_catalog_exposes_versions_and_licenses(client: TestClient) -> None:
    items = client.get("/api/v1/rulesets").json()["items"]
    by_id = {item["id"]: item for item in items}

    assert {"coc7e", "dnd5e_srd", "custom_d100", "d100_core"} <= set(by_id)

    custom_versions = {
        version["version"]: version for version in by_id["custom_d100"]["versions"]
    }
    assert custom_versions["2.0"]["is_default"] is True
    assert custom_versions["1.0"]["status"] == "legacy_selectable"

    dnd_version = by_id["dnd5e_srd"]["versions"][0]
    assert dnd_version["license"]["spdx"] == "CC-BY-4.0"
    assert dnd_version["license"]["attribution"]

    coc_version = by_id["coc7e"]["versions"][0]
    assert coc_version["license"]["compatibility_notice"]


def test_session_view_exposes_ruleset_module_and_dynamic_panel(
    client: TestClient,
) -> None:
    created = client.post("/api/v1/demo/sessions").json()

    assert created["ruleset"]["id"] == "custom_d100"
    assert created["ruleset"]["engine_key"] == "custom_d100_v1"
    assert created["module"]["id"] == "lighthouse_30"
    assert created["character_panel"]["template"] == "custom_d100.v1"
    assert {section["id"] for section in created["character_panel"]["sections"]} >= {
        "vitals",
        "skills",
    }
    # 旧扁平字段仍保留一个版本，避免旧前端与旧测试立刻失效。
    assert created["character"]["hp"] == 12


def test_static_assets_expose_mode_picker_and_dynamic_panel(
    client: TestClient,
) -> None:
    html = client.get("/").text
    assert 'id="mode-overlay"' in html
    assert 'id="mode-grid"' in html
    assert 'id="lobby-view"' in html
    assert 'id="game-view"' in html
    assert 'id="lobby-switch-mode"' in html
    assert 'id="lobby-mode-label"' in html
    assert 'id="account-btn"' in html
    assert 'id="friends-btn"' in html
    assert 'id="characters-btn"' in html
    assert 'id="room-list"' in html
    assert 'id="composer-note"' in html
    assert 'id="create-room-modal"' in html
    assert 'id="preset-options"' in html
    assert 'id="room-character-select"' not in html
    assert 'id="room-dm-mode"' in html
    assert 'id="room-story-source"' in html
    assert 'id="room-time-target"' in html
    assert 'id="room-visibility"' in html
    assert 'id="room-allow-late"' in html
    assert 'id="room-allow-custom"' in html
    assert 'id="preset-section"' in html
    assert 'id="preset-pregen-label"' in html
    assert 'id="room-rules-label"' in html
    assert 'id="room-rules-row"' in html
    assert 'id="create-tags"' in html
    assert 'id="match-modal"' in html
    assert 'id="match-tags"' in html
    assert 'id="character-create-view"' in html
    assert 'id="agent-messages"' in html
    assert 'id="notebook-add-selection"' in html
    assert 'id="side-backpack-view"' in html
    assert 'id="backpack-public"' in html
    assert 'id="backpack-personal"' in html
    assert 'id="backpack-search"' in html
    assert 'id="backpack-trash"' in html
    assert 'id="warehouse-btn"' in html
    assert 'id="warehouse-drawer"' in html
    assert 'id="warehouse-search"' in html
    assert 'id="account-backpack-search"' in html
    assert 'id="account-backpack-list"' in html
    assert 'id="warehouse-history"' in html
    assert 'id="transfer-menu"' in html
    assert 'id="create-character-btn"' in html
    assert 'id="import-character-btn"' in html
    assert 'id="room-create-character-btn"' in html
    assert 'id="waiting-character-select"' in html
    assert 'id="waiting-character-avatar"' in html
    assert 'id="waiting-character-bg"' in html
    assert 'id="room-tag-filter"' in html
    assert 'id="room-tag-toggle"' in html
    assert 'id="character-avatar"' in html
    assert 'id="character-avatar-file"' in html
    assert 'id="room-avatar-img"' in html
    assert 'id="zone-detail-modal"' in html
    assert 'id="lobby-graveyard-card"' in html
    assert 'id="back-lobby-btn"' in html
    assert 'id="waiting-panel"' in html
    assert 'id="ready-btn"' in html
    assert 'id="start-room-btn"' in html
    assert 'id="pause-room-btn"' in html
    assert "今天想玩什么" in html
    assert 'id="character"' in html
    # 角色预览只在对局视图，不在大厅。
    assert 'id="lobby-character"' not in html
    # GM / 玩家头像只在对局视图里，不在大厅。
    assert html.index('id="game-view"') < html.index('id="players"')

    script = client.get("/static/app.js").text
    assert "/api/v1/rooms" in script
    assert "/api/v1/me/lobby" in script
    assert "/api/v1/me/characters/chat" in script
    assert "MODE_META" in script
    assert "defaultTags" in script
    assert "mode-card" in script
    assert "character_panel" in script
    assert "renderPanel" in script
    assert "openMatchModal" in script
    assert "openCharacterCreate" in script
    assert "renderCharacterList" in script
    assert "renderTagCatalog" in script
    assert "importCharacterFile" in script
    assert "handleWaitingCharacterAction" in script
    assert "editingCharacterId" in script
    assert "openZoneDetail" in script
    assert "renderGridMap" in script
    assert "modeFromRuleset" in script
    assert "connectWebSocket" in script
    assert "/items?profile_id=" in script
    assert "useBackpackItem" in script
    assert "discardBackpackItem" in script
    assert "/api/v1/me/warehouse" in script
    assert "/api/v1/me/backpack" in script
    assert "loadWarehouse" in script
    assert "loadAccountBackpack" in script
    assert "moveWarehouseToBackpack" in script
    assert "/me/warehouse/history" in script
    assert "loadWarehouseHistory" in script
    assert "deleteAccountItem" in script
    assert "showTransferMenu" in script
    assert "moveBackpackToWarehouse" in script
    assert "toggleReady" in script
    assert "startRoom" in script
    assert "friendsDrawer" in script
    assert "charactersDrawer" in script
    assert "accountDrawer" in script
    assert "playClockLabel" in script
    assert "applyComposerNote" in script
    assert "message-badge" in script
    # 属性点输入不能越界，剩余点数不允许出现负数。
    assert "attributeInputLimits" in script
    assert "applyAttributeInput" in script
    # 预设故事允许选择该模组自己的预制角色。
    assert "renderPresetPregens" in script
    assert 'id="preset-pregen-select"' in html

    for name in ("coc", "dnd", "custom", "avatar-detective"):
        image = client.get(f"/static/images/{name}.svg")
        assert image.status_code == 200
        assert "<svg" in image.text


def test_unknown_profile_header_returns_404(client: TestClient) -> None:
    response = client.get("/api/v1/me", headers={"X-Profile-Id": "999999"})

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "PROFILE_NOT_FOUND"


def test_session_view_reports_real_playtime(client: TestClient) -> None:
    """右上角展示真实游玩时间：开局前为 0，开局后递增，结束后冻结。"""
    coc = _by_slot(_profiles(client), "coc")
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": coc["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    room_id = created["session_id"]
    # 等待区尚未开局：没有开始时间，游玩时长为 0。
    assert created["started_at"] is None
    assert created["ended_at"] is None
    assert created["elapsed_sec"] == 0

    started = client.post(
        f"/api/v1/rooms/{room_id}/start", params={"profile_id": coc["id"]}
    ).json()
    assert started["status"] == "playing"
    assert started["started_at"].endswith("Z")
    assert started["elapsed_sec"] >= 0

    # 固定开始/结束时间，验证结束后时长冻结在 ended_at 而不是继续增长。
    with db_session() as session:
        room = session.get(Room, room_id)
        room.started_at = utcnow() - timedelta(seconds=125)
        room.ended_at = utcnow() - timedelta(seconds=5)
        room.status = "ended"
        room.state_json = {**(room.state_json or {}), "ending": "钟声响起。"}
        session.commit()

    view = client.get(
        f"/api/v1/rooms/{room_id}", params={"profile_id": coc["id"]}
    ).json()
    assert view["ended"] is True
    assert view["started_at"].endswith("Z")
    assert view["ended_at"].endswith("Z")
    # 125 秒 - 5 秒 = 120 秒；允许 1 秒的执行误差。
    assert 119 <= view["elapsed_sec"] <= 121
