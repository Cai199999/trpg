"""前端 Vite 化配置与入口回退测试。"""

from __future__ import annotations

import json
from pathlib import Path


def test_vite_project_config_and_entry() -> None:
    package = json.loads(Path("package.json").read_text(encoding="utf-8"))
    assert package["private"] is True
    assert package["scripts"]["dev"].startswith("vite")
    assert package["scripts"]["build"].startswith("vite build")
    assert any(key.startswith("vite") for key in package["devDependencies"])

    config = Path("vite.config.js").read_text(encoding="utf-8")
    assert 'root: "app/static"' in config
    assert '"/api"' in config
    assert '"/ws"' in config
    assert "ws: true" in config
    assert "/static/dist/" in config

    html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert '<base href="/static/" />' in html
    assert '<script type="module" src="./app.js?v=20261217-04"></script>' in html
    assert 'href="./style.css?v=20261217-01"' in html


def test_frontend_index_prefers_built_dist_and_falls_back(tmp_path: Path) -> None:
    from app.config import resolve_frontend_index

    static_dir = tmp_path / "static"
    static_dir.mkdir()
    source = static_dir / "index.html"
    source.write_text("<html>source</html>", encoding="utf-8")
    assert resolve_frontend_index(static_dir) == source

    dist = static_dir / "dist"
    dist.mkdir()
    built = dist / "index.html"
    built.write_text("<html>built</html>", encoding="utf-8")
    assert resolve_frontend_index(static_dir) == built


def test_frontend_skips_story_prep_for_preset_host_dm() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    assert "created.state?.story_prep_skipped" in script
    assert 'config.story_source === "preset"' in script
    assert "if (config.dm_mode && !skipStoryPrep) openStoryPrep();" in script


def test_react_web_scaffold_is_isolated_from_legacy_frontend() -> None:
    package = json.loads(Path("web/package.json").read_text(encoding="utf-8"))
    assert package["scripts"]["build"].startswith("tsc --noEmit && vite build")
    assert "react" in package["dependencies"]
    assert "react-router-dom" in package["dependencies"]
    assert "zustand" in package["dependencies"]
    config = Path("web/vite.config.ts").read_text(encoding="utf-8")
    assert '"/api"' in config and '"/ws"' in config
    assert "5192" in config
    for path in (
        "web/index.html",
        "web/src/main.tsx",
        "web/src/App.tsx",
        "web/src/api/http.ts",
        "web/src/stores/appStore.ts",
        "web/src/pages/AuthPage.tsx",
        "web/src/pages/ModePage.tsx",
        "web/src/pages/LobbyPage.tsx",
        "web/src/pages/RoomPage.tsx",
        "web/src/styles.css",
    ):
        assert Path(path).is_file(), path
    # 旧前端源码保持原位置不动，默认 legacy 模式继续可用。
    assert Path("app/static/index.html").is_file()
    assert Path("app/static/app.js").is_file()
    assert Path("app/static/style.css").is_file()
    http = Path("web/src/api/http.ts").read_text(encoding="utf-8")
    assert 'TOKEN_KEY = "trpg.auth.token"' in http
    assert 'headers.set("X-Mode", activeMode)' in http
    room_page = Path("web/src/pages/RoomPage.tsx").read_text(encoding="utf-8")
    lobby_api = Path("web/src/api/lobby.ts").read_text(encoding="utf-8")
    for marker in (
        "decideMemberCharacter",
        "setRoomCharacter",
        "setStoryInjection",
        "setReady",
        "roomControl",
        "sendRoomChat",
        "storyChat",
        "publishRoom",
    ):
        assert marker in room_page or marker in lobby_api
    assert "story_prep_skipped" in room_page
    game_stage = Path("web/src/components/GameStage.tsx").read_text(encoding="utf-8")
    game_api = Path("web/src/api/game.ts").read_text(encoding="utf-8")
    ws_hook = Path("web/src/hooks/useRoomSocket.ts").read_text(encoding="utf-8")
    for marker in (
        "sendActionStream",
        "answerQuestion",
        "replySecretThread",
        "sendDiscussion",
        "swipeLastNarration",
        "useRoomSocket",
        "streamingText",
        "ending_choices",
    ):
        assert (
            marker in game_stage or marker in game_api or marker in ws_hook
        ), marker
    assert "/actions/stream" in game_api
    assert "/ws/rooms/" in ws_hook
    for path, markers in (
        ("web/src/components/ItemsPanel.tsx", ("fetchBackpack", "useBackpackItem", "shareBackpackItem")),
        ("web/src/components/GmAssistPanel.tsx", ("sendGmAssist", "sendGmNarration", "fetchGmApprovals")),
        ("web/src/components/FeedbackControl.tsx", ("submitAgentMessageFeedback", "fetchFeedbackReasons")),
        ("web/src/api/extras.ts", ("/items", "/gm-approvals", "/gm-assist", "/feedback/agent-message")),
    ):
        text = Path(path).read_text(encoding="utf-8")
        for marker in markers:
            assert marker in text, (path, marker)
    assert "dice-overlay-react" in game_stage
    lobby_page = Path("web/src/pages/LobbyPage.tsx").read_text(encoding="utf-8")
    for marker in (
        "room-tag-filter",
        "create-tag-section",
        "QuickMatchModal",
        "/api/v1/me/lobby/match",
        "请至少选择一个故事标签",
    ):
        assert marker in lobby_page, marker
    for path, markers in (
        ("web/src/components/MapPanel.tsx", ("fetchZoneDetail", "fetchSplitScenes", "joinSplitScene", "rejoinParty")),
        ("web/src/components/CharacterPanel.tsx", ("character_panel", "self_status")),
        ("web/src/components/CombatHud.tsx", ("死亡豁免", "防御并结束回合", "给自己急救")),
        ("web/src/api/extras.ts", ("/zones/", "/scenes", "/rejoin")),
    ):
        text = Path(path).read_text(encoding="utf-8")
        for marker in markers:
            assert marker in text, (path, marker)
    assert "CombatHud" in game_stage and "MapPanel" in game_stage
    account_api = Path("web/src/api/account.ts").read_text(encoding="utf-8")
    for marker in (
        "/me/characters",
        "/me/warehouse",
        "/me/backpack",
        "/chat/stream",
        "depositToWarehouse",
    ):
        assert marker in account_api, marker
    for path, marker in (
        ("web/src/components/CharacterManagerModal.tsx", "characterAgentChat"),
        ("web/src/components/CharacterManagerModal.tsx", "手动填写"),
        ("web/src/components/CharacterManagerModal.tsx", "setPath"),
        ("web/src/components/WarehouseModal.tsx", "fetchWarehouse"),
        ("web/src/components/ItemsPanel.tsx", "存仓库"),
    ):
        assert marker in Path(path).read_text(encoding="utf-8")


def test_frontend_mode_react_switch_and_fallback(tmp_path: Path) -> None:
    from app.config import resolve_frontend_index

    static_dir = tmp_path / "static"
    static_dir.mkdir()
    source = static_dir / "index.html"
    source.write_text("legacy-source", encoding="utf-8")
    old_dist = static_dir / "dist"
    old_dist.mkdir()
    old_built = old_dist / "index.html"
    old_built.write_text("legacy-built", encoding="utf-8")
    web_dist = tmp_path / "web-dist"
    web_dist.mkdir()
    react_index = web_dist / "index.html"
    react_index.write_text("react", encoding="utf-8")

    # 默认 legacy 不读取 React 构建。
    assert resolve_frontend_index(
        static_dir, frontend_mode="legacy", web_dist_dir=web_dist
    ) == old_built
    # react 模式且构建存在时切换到独立 React 入口。
    assert resolve_frontend_index(
        static_dir, frontend_mode="react", web_dist_dir=web_dist
    ) == react_index
    # react 模式构建缺失时自动回退旧入口，避免切前端导致平台不可用。
    assert resolve_frontend_index(
        static_dir, frontend_mode="react", web_dist_dir=tmp_path / "missing"
    ) == old_built


def test_room_creating_overlay_in_legacy_and_react() -> None:
    legacy_html = Path("app/static/index.html").read_text(encoding="utf-8")
    legacy_js = Path("app/static/app.js").read_text(encoding="utf-8")
    legacy_css = Path("app/static/style.css").read_text(encoding="utf-8")
    react_lobby = Path("web/src/pages/LobbyPage.tsx").read_text(encoding="utf-8")
    react_css = Path("web/src/styles.css").read_text(encoding="utf-8")

    assert 'id="room-creating-overlay"' in legacy_html
    assert "故事正在生成中" in legacy_html
    assert "showRoomCreatingOverlay" in legacy_js
    assert "hideRoomCreatingOverlay" in legacy_js
    assert ".room-creating-backdrop" in legacy_css and "filter: blur" in legacy_css
    assert ".room-creating-spinner" in legacy_css
    assert "function RoomCreatingOverlay" in react_lobby
    assert "故事正在生成中" in react_lobby
    assert "onCreatingChange(true)" in react_lobby
    assert "creatingRoom && <RoomCreatingOverlay" in react_lobby
    assert ".room-creating-backdrop" in react_css and "filter: blur" in react_css
    assert ".room-creating-spinner" in react_css
