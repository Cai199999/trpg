"""v4 Phase D2：滚动规划、Fabula/Syuzhet 与一致性检查。"""

from __future__ import annotations

import copy
import json

from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_blueprint import (
    check_projection_drift,
    create_story_blueprint,
    project_blueprint_to_run_sheet,
    validate_blueprint,
)
from app.domain.story_planning import (
    check_story_consistency,
    ensure_story_planning,
    story_planning_report,
)


def _generated() -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "记者",
            "important_place": "海边的旧灯塔",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        seed=3,
    )


def test_generated_story_has_compass_horizon_rolling_plan() -> None:
    sheet = _generated()
    compass = sheet["compass"]
    assert compass["controlling_idea"]
    assert compass["dramatic_question"]
    assert compass["world_fact_ids"]
    assert compass["characters"]
    assert compass["ending_constraints"]
    assert compass["foreshadowing_ids"]
    rolling = sheet["rolling_plan"]
    assert rolling["policy"]["mode"] == "compass_horizon"
    assert rolling["policy"]["sequences_per_wave"] == 2
    assert rolling["complete"] is True
    sequence_ids = [seq["id"] for seq in sheet["sequences"]]
    covered_sequence_ids = [
        seq_id
        for wave in rolling["waves"]
        for seq_id in wave["horizon_sequence_ids"]
    ]
    assert covered_sequence_ids == sequence_ids
    assert all(wave["expanded_node_ids"] for wave in rolling["waves"])
    assert all("ledger_snapshot" in wave for wave in rolling["waves"])
    # 第一波最多看到 2 个序列，后续序列只能作为 preview。
    if len(rolling["waves"]) > 1:
        assert len(rolling["waves"][0]["horizon_sequence_ids"]) <= 2
        assert rolling["waves"][0]["next_sequence_preview"]


def test_generated_fabula_and_syuzhet_keep_limited_knowledge() -> None:
    sheet = _generated()
    fabula = sheet["fabula"]
    events = sheet["event_graph"]
    assert len(fabula) == len(events)
    orders = [item["time_order"] for item in fabula]
    assert orders == sorted(orders)
    gm_truth = sheet["gm_truth"]
    for step in fabula:
        assert step["actor_views"]
        assert step["knowledge_changes"]
        for view in step["actor_views"]:
            known = set(view.get("known_fact_ids") or [])
            forbidden = set(view.get("forbidden_fact_ids") or [])
            assert not (known & forbidden), (step["id"], view["actor_id"])
            assert "gm_truth" in forbidden
            serialized = json.dumps(view, ensure_ascii=False)
            assert gm_truth not in serialized
            assert "secret" not in view
    assert all(
        view.get("actor_id") == "party"
        and "gm_truth" in set(view.get("forbidden_fact_ids") or [])
        for step in fabula
        for view in step["actor_views"]
        if view.get("actor_id") == "party"
    )
    syuzhet = sheet["syuzhet"]
    entries = syuzhet["entries"]
    assert len(entries) == len(sheet["key_nodes"])
    node_order = [entry["node_id"] for entry in entries]
    assert node_order == [node["id"] for node in sheet["key_nodes"]]
    seen_future: set[str] = set()
    clue_by_node: dict[str, set[str]] = {}
    for clue in sheet["clues"]:
        clue_by_node.setdefault(clue["node_id"], set()).add(clue["id"])
    for entry in entries:
        node_id = entry["node_id"]
        gate = entry["knowledge_gate"]
        allowed = set(gate["allowed_clue_ids"])
        assert allowed <= clue_by_node.get(node_id, set())
        assert "gm_truth" in gate["forbidden_fact_ids"]
        assert not (allowed & seen_future)
        assert entry["fabula_event_id"]
        seen_future |= allowed
    report = story_planning_report(sheet)
    assert report["compass_present"] is True
    assert report["rolling_plan_complete"] is True
    assert report["fabula_event_count"] == len(events)
    assert report["fabula_actor_view_count"] >= len(events) * 2
    assert report["syuzhet_entry_count"] == len(sheet["key_nodes"])
    assert report["consistency_ok"] is True
    assert report["consistency_error_count"] == 0


def test_consistency_check_detects_knowledge_leak_and_bad_foreshadow_order() -> None:
    sheet = _generated()
    broken = copy.deepcopy(sheet)
    party_view = next(
        view
        for step in broken["fabula"]
        for view in step["actor_views"]
        if view["actor_id"] == "party"
    )
    party_view["known_fact_ids"].append("gm_truth")
    # 删除 fs_gm_truth 的 plant 操作但保留 reveal，模拟提前揭开。
    broken["foreshadowing_plan"] = [
        {
            "node_id": item["node_id"],
            "ops": [
                op
                for op in item["ops"]
                if not (
                    op["foreshadow_id"] == "fs_gm_truth"
                    and op["op"] == "plant"
                )
            ],
        }
        for item in broken["foreshadowing_plan"]
    ]
    result = check_story_consistency(broken)
    assert result["ok"] is False
    codes = {item["code"] for item in result["issues"]}
    assert "knowledge_boundary.violation" in codes
    assert "knowledge_boundary.truth_leak" in codes
    assert "foreshadowing.reveal_before_plant" in codes
    assert result["summary"]["knowledge_leak_violations"] >= 1
    # 幂等刷新会把一致性问题保留在报告中，不静默吞掉。
    refreshed = ensure_story_planning(copy.deepcopy(broken))
    assert refreshed["consistency_check"]["ok"] is False


def test_planning_structures_survive_blueprint_roundtrip() -> None:
    sheet = _generated()
    blueprint = create_story_blueprint(sheet, source="generated", status="approved")
    projected = project_blueprint_to_run_sheet(blueprint)
    for key in ("compass", "rolling_plan", "fabula", "syuzhet", "consistency_check"):
        assert projected[key] == sheet[key], key
    assert check_projection_drift(blueprint, {**sheet, "blueprint": blueprint}) == []
    errors = [item for item in validate_blueprint(blueprint) if item["severity"] == "error"]
    assert errors == []


def test_layered_story_contains_planning_structures() -> None:
    seen: list[str] = []

    def fake_llm(stage: str, upstream: dict, request: dict) -> dict:
        seen.append(stage)
        if stage == "theme":
            return {"title": "分层规划的灯塔"}
        return {}

    story = StoryGeneratorService().generate_layered_story(
        llm_call=fake_llm,
        model="fake-stage-model",
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        seed=17,
    )
    assert seen
    assert story["compass"]
    assert story["rolling_plan"]["waves"]
    assert story["fabula"]
    assert story["syuzhet"]["entries"]
    assert story["consistency_check"]["ok"] is True
    assert story["blueprint"]["stages"]["outline"]["content"]["rolling_plan"]
