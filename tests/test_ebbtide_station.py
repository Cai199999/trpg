"""60 分钟 CoC 半预设模组「退潮电台」：内容加载、预设大厅与开局链路。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import module_graph_report


def _coc_profile(client: TestClient) -> dict:
    return next(
        item
        for item in client.get("/api/v1/me/profiles").json()["items"]
        if item["slot"] == "coc"
    )


def test_ebbtide_station_manifest_module_and_graph_are_complete() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    pack = ContentPackLoader().get("core_coc7e", "1.0.0")
    module = pack.module("the_ebbtide_station")
    assert module.duration_min == 60
    assert module.preset_tier == "semi"
    assert module.title == "退潮电台"
    data = module.data
    graph = module_graph_report(data)
    assert graph["status"] == "pass"
    assert graph["node_count"] == 6
    assert graph["ending_count"] == 7
    assert graph["unreachable_nodes"] == []
    assert graph["unknown_links"] == []
    assert graph["missing_clue_refs"] == []
    # 公共摘要不泄露 NPC 秘密与 GM 真相。
    summary_text = str(module.summary)
    assert "何阿婆" not in summary_text
    assert "陈渡" not in summary_text
    assert "潮钟" not in summary_text or "广播" in summary_text
    assert "以名为闸" not in summary_text
    assert pack.pregens["su_he"].module_ids == ("the_ebbtide_station",)
    assert pack.pregens["chen_mu"].module_ids == ("the_ebbtide_station",)
    mock_stages = [stage["id"] for stage in module.mock_script["stages"]]
    assert {"start", "kn_01", "kn_02", "kn_02b", "kn_03", "kn_04", "kn_05"} <= set(
        mock_stages
    )


def test_ebbtide_station_lobby_and_room_creation(client: TestClient) -> None:
    profile = _coc_profile(client)
    lobby = client.get("/api/v1/me/lobby", params={"profile_id": profile["id"]}).json()[
        "lobby"
    ]
    presets = {item["id"]: item for item in lobby["official_presets"]}
    new = presets["the_ebbtide_station"]
    assert new["duration_min"] == 60
    assert new["preset_tier"] == "semi"
    assert [item["id"] for item in new["pregens"]] == ["su_he", "chen_mu"]

    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_ebbtide_station",
            "character": {"source": "pregen", "id": "su_he"},
        },
    )
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["module"]["id"] == "the_ebbtide_station"
    assert body["character"]["name"] == "苏禾"

    # 预设角色不能跨模组使用。
    rejected = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_ebbtide_station",
            "character": {"source": "pregen", "id": "ada_morrow"},
        },
    )
    assert rejected.status_code == 404
    assert rejected.json()["error"]["code"] == "CHARACTER_NOT_FOUND"


def test_ebbtide_station_mock_start_and_gate_action() -> None:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_ebbtide_station",
            character={"source": "pregen", "id": "chen_mu"},
        )
    )
    service = GameService()
    started = service.start(room_id, profile_id=profile["id"])
    assert started.title == "退潮电台"
    assert "退潮" in started.messages[0].text
    view = service.act(room_id, "我检查观测站铁门和门锁", profile_id=profile["id"])
    assert view is not None
    texts = " ".join(message.text for message in view.messages)
    assert "铁门" in texts or "广播" in texts
    assert all("以名为闸" not in message.text for message in view.messages)
