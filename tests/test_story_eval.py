import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.application.story_eval_service import (
    element_integration_report,
    golden_report,
    module_graph_report,
    room_report,
    style_report,
    tension_probe_score,
    vad_arc_report,
    world_response_report,
)


def _sheet() -> dict:
    return {
        "key_nodes": [
            {
                "id": "kn_01",
                "required_facts": ["事实一"],
                "links": [{"to": "kn_02", "kind": "clue"}],
                "key_items": [{"name": "钥匙", "clue_id": "clue_01"}],
            },
            {"id": "kn_02", "required_facts": ["事实二"], "links": []},
        ],
        "clues": [{"id": "clue_01"}],
        "endings": [
            {"id": "ending_good", "default": True},
            {"id": "ending_lost", "guaranteed": True},
        ],
    }


def test_module_graph_passes_complete_graph() -> None:
    report = module_graph_report(_sheet())
    assert report["status"] == "pass"
    assert report["unreachable_nodes"] == []
    assert report["unknown_links"] == []
    assert report["guaranteed_endings"] == ["ending_lost"]


def test_module_graph_fails_unknown_link_and_missing_guaranteed() -> None:
    sheet = _sheet()
    sheet["key_nodes"][1]["links"] = [{"to": "kn_99"}]
    sheet["endings"] = [{"id": "ending_good", "default": True}]
    report = module_graph_report(sheet)
    assert report["status"] == "fail"
    assert report["unknown_links"]
    assert "缺少 guaranteed 结局" in report["fail_reasons"]


def test_module_graph_warns_unreachable_node() -> None:
    sheet = _sheet()
    sheet["key_nodes"].extend(
        [
            {"id": "kn_orphan_a", "links": [{"to": "kn_orphan_b"}]},
            {"id": "kn_orphan_b", "links": [{"to": "kn_orphan_a"}]},
        ]
    )
    report = module_graph_report(sheet)
    assert report["status"] == "warn"
    assert "kn_orphan_a" in report["unreachable_nodes"]
    assert "kn_orphan_b" in report["unreachable_nodes"]


def test_all_content_module_graphs_are_not_fail() -> None:
    from app.infrastructure.content.loader import ContentPackLoader

    for pack in ContentPackLoader().load_all():
        for module in pack.modules.values():
            report = module_graph_report(module.data)
            assert report["status"] != "fail", (
                pack.id,
                module.id,
                report["fail_reasons"],
            )


def test_element_integration_detects_retained_and_missing() -> None:
    events = [
        {"seq": 1, "type": "narrative.completed", "payload": {"text": "你摸到怀表。"}},
        {"seq": 2, "type": "room.chat", "payload": {"text": "小心那块怀表。"}},
        {
            "seq": 3,
            "type": "narrative.completed",
            "payload": {"text": "铜片掉在地上。"},
        },
        {"seq": 4, "type": "ending.reached", "payload": {"summary": "怀表停了。"}},
    ]
    report = element_integration_report(events, ["怀表", "铜片", "不存在"])
    rows = {item["element"]: item for item in report["elements"]}
    assert rows["怀表"]["retained"] is True
    assert rows["怀表"]["integrated"] is True
    assert rows["铜片"]["retained"] is False
    assert rows["不存在"]["mention_count"] == 0
    assert report["summary"]["total"] == 3


def test_world_response_detects_npc_and_time_consequences() -> None:
    events = [
        {
            "seq": 1,
            "type": "action.declared",
            "payload": {"text": "我检查门厅"},
        },
        {
            "seq": 2,
            "type": "narrative.completed",
            "payload": {"text": "门厅很安静。"},
        },
        {
            "seq": 3,
            "type": "action.declared",
            "payload": {"text": "我威胁维尔太太"},
        },
        {
            "seq": 4,
            "type": "npc.talk",
            "payload": {"npc_id": "mrs_vale", "outcome": "failure"},
        },
        {
            "seq": 5,
            "type": "state.changed",
            "payload": {"field": "clock_min", "before": 1, "after": 3},
        },
        {
            "seq": 6,
            "type": "narrative.completed",
            "payload": {"text": "她的态度冷了下来。"},
        },
    ]
    report = world_response_report(events)
    assert report["summary"]["turns"] == 2
    assert report["turns"][0]["meaningful"] is False
    assert report["turns"][1]["npc_responded"] is True
    assert report["turns"][1]["time_advanced"] is True
    assert report["summary"]["meaningful"] == 1


def test_style_report_measures_length_and_dialogue() -> None:
    events = [
        {
            "type": "action.declared",
            "payload": {"text": "我检查门厅"},
        },
        {
            "type": "narrative.completed",
            "payload": {"text": "维尔太太说：「别上楼。」雨还在下。"},
        },
        {
            "type": "narrative.completed",
            "payload": {"text": "你听见楼上传来脚步声。"},
        },
        {
            "type": "map.token_moved",
            "payload": {"from": "gate", "to": "hall"},
        },
    ]
    report = style_report(events, {"npcs": [{"name": "维尔太太"}]})
    assert report["narrations"] == 2
    assert report["actions"] == 1
    assert report["npc_mentions"] == {"维尔太太": 1}
    assert report["scene_transitions"] == 1
    assert report["dialogue_char_rate"] > 0


def test_vad_arc_detects_negative_high_arousal_scene() -> None:
    events = [
        {
            "type": "narrative.completed",
            "payload": {"text": "你听见尖叫。黑暗里有怪物，恐惧让你无法呼吸。"},
        },
        {
            "type": "narrative.completed",
            "payload": {"text": "壁炉很温暖，大家笑了，感到安心。"},
        },
    ]
    report = vad_arc_report(events)
    assert report["available"] is True
    assert report["sentence_count"] >= 2
    assert report["coverage"] > 0
    assert "mean_valence" in report
    assert "mean_arousal" in report
    assert "flat" in report


def test_tension_probe_scores_prediction_hit_rate() -> None:
    actual = "你们把艾德蒙的名字刻回钟腹，古堡恢复安静。"
    predictions = [
        "你们把名字刻回钟腹。",
        "你们逃出古堡。",
        "钟声彻底停止。",
    ]
    report = tension_probe_score(actual, predictions)
    assert report["samples"] == 3
    assert report["hits"] >= 1
    assert 0 <= report["hit_rate"] <= 1
    assert report["tension"] == round(1 - report["hit_rate"], 3)


def test_golden_report_marks_historical_deviations() -> None:
    golden = json.loads(
        Path("data/golden/stories/the_sleepless_castle_room104.json").read_text(
            encoding="utf-8"
        )
    )
    report = golden_report(golden)
    assert report["status"] == "fail"
    assert "single_public_check_per_turn" in report["failed_gates"]
    assert "single_ai_message_per_narrative" in report["failed_gates"]
    assert report["gates"]["single_public_check_per_turn"]["max"] == 2
    assert report["gates"]["single_ai_message_per_narrative"]["max"] == 6
    # 黄金集报告同时提供结构指标（转折/线索/节点/回合），用于比较叙事结构而非文风模仿。
    assert report["structure"]["turns"] >= 1
    assert report["structure"]["clues_discovered"] >= 1
    assert report["structure"]["nodes_resolved"] >= 1


def test_room_report_covers_structural_metrics(client: TestClient) -> None:
    profile = next(
        item
        for item in client.get("/api/v1/me/profiles").json()["items"]
        if item["slot"] == "coc"
    )
    created = client.post(
        "/api/v1/rooms",
        json={
            "profile_id": profile["id"],
            "ruleset_id": "coc7e",
            "content_pack_id": "core_coc7e",
            "module_id": "the_thirteenth_bell",
            "character": {"source": "pregen", "id": "reporter"},
        },
    ).json()
    room_id = created["session_id"]
    client.post(f"/api/v1/rooms/{room_id}/start?profile_id={profile['id']}")
    client.post(
        f"/api/v1/rooms/{room_id}/actions?profile_id={profile['id']}",
        json={"text": "我调查钟楼门上的抓痕"},
    )

    report = room_report(room_id)
    assert report["schema_version"] == "story_eval.v1"
    assert report["kind"] == "room"
    assert report["observed"]["actions"] >= 1
    assert report["graph"]["status"] != "fail"
    assert "single_public_check_per_turn" in report["gates"]
    assert "single_ai_message_per_narrative" in report["gates"]
    assert "visible_tool_errors" in report["observed"]
    assert "rag_hits" in report["observed"]
    assert "rag_used_rate" in report["observed"]
