"""P1 八条生成质量缺口的确定性拦截/补齐回归。"""

from __future__ import annotations

import copy

from app.application.story_generator_service import StoryGeneratorService
from app.application.story_review_service import StoryReviewService
from app.domain.story_depth import (
    antagonist_status,
    build_timeline_anchors,
    ensure_story_depth,
    npc_differentiation_report,
    protagonist_stakes_status,
    story_depth_report,
    story_quality_issues,
    timeline_validation_issues,
)
from app.domain.story_planning import check_story_consistency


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
            "occupation": "调查记者",
            "important_person": "失踪的守塔人",
            "meaningful_place": "海边的旧灯塔",
            "precious_item": "采访笔记本",
        },
        seed=3,
    )


def _review_codes(story: dict) -> set[str]:
    result = StoryReviewService().review_story(story)
    return {item["code"] for item in result["issues"]}


def test_generated_story_satisfies_eight_quality_gaps() -> None:
    sheet = _generated()
    assert sheet["antagonist"]["goal"]
    assert sheet["antagonist"]["means"]
    assert sheet["antagonist"]["pressure"]
    assert sheet["antagonist"]["voice"]["sample_lines"]
    assert antagonist_status(sheet)["present"] is True

    differentiation = npc_differentiation_report(sheet)
    assert differentiation["distinct"] is True
    assert len(sheet["npcs"]) >= 2
    desires = {npc["desire"] for npc in sheet["npcs"]}
    fears = {npc["fear"] for npc in sheet["npcs"]}
    assert len(desires) == len(sheet["npcs"])
    assert len(fears) == len(sheet["npcs"])
    assert all(npc["voice"]["tone"] for npc in sheet["npcs"])

    stakes = sheet["protagonist_profile"]
    assert stakes["fear"] and stakes["stakes"]
    assert stakes["personal_cost"] and stakes["relationship_binding"]
    assert protagonist_stakes_status(sheet)["in_scene_briefs"] is True
    assert all(
        node["scene_card"]["protagonist_stakes"]["personal_cost"]
        for node in sheet["key_nodes"]
    )

    key_items = [
        item
        for node in sheet["key_nodes"]
        for item in node.get("key_items") or []
    ]
    assert key_items
    for item in key_items:
        provenance = item["key_item_provenance"]
        assert provenance["setup_node"]
        assert provenance["owner_type"] == "node"
        assert provenance["owner"]
        assert provenance["acquire_path"]
    entry = next(node for node in sheet["key_nodes"] if node.get("key_items"))
    required = " ".join(entry["required_facts"])
    assert key_items[0]["name"] in required
    assert any(word in required for word in ("取得", "持有", "获得"))

    anchors = sheet["timeline_anchors"]
    assert anchors and anchors[0]["node_ids"]
    assert all(anchor["day_index"] >= 1 for anchor in anchors)
    assert timeline_validation_issues(sheet) == []

    report = story_depth_report(sheet)
    assert report["antagonist_present"] is True
    assert report["npc_distinct"] is True
    assert report["protagonist_stakes_present"] is True
    assert report["protagonist_stakes_in_scene_briefs"] is True
    assert report["key_item_provenance_count"] == report["key_item_count"]
    assert report["timeline_anchor_count"] >= 1
    assert report["timeline_anchor_node_coverage"] == 1.0

    # 生成器产出的故事本身满足全部 8 条质量规则。
    assert story_quality_issues(sheet) == []
    assert sheet["story_review"]["warning_count"] == 0
    assert sheet["story_review"]["error_count"] == 0


def test_review_detects_duplicate_npc_function_and_voice() -> None:
    broken = copy.deepcopy(_generated())
    broken["npcs"][1]["desire"] = broken["npcs"][0]["desire"]
    broken["npcs"][1]["fear"] = broken["npcs"][0]["fear"]
    broken["npcs"][1]["voice"] = copy.deepcopy(broken["npcs"][0]["voice"])
    broken["npcs"][1]["reply"] = broken["npcs"][0]["reply"]
    codes = _review_codes(broken)
    assert "character.duplicate_npc_function" in codes


def test_review_detects_missing_antagonist_and_protagonist_stakes() -> None:
    broken = copy.deepcopy(_generated())
    broken.pop("antagonist", None)
    for npc in broken["npcs"]:
        npc.pop("is_antagonist", None)
    for key in ("fear", "stakes", "personal_cost", "relationship_binding"):
        broken["protagonist_profile"].pop(key, None)
    for node in broken["key_nodes"]:
        node["scene_card"].pop("protagonist_stakes", None)
    codes = _review_codes(broken)
    assert "character.antagonist_absent" in codes
    assert "character.protagonist_stake_missing" in codes
    assert "scene.protagonist_stake_missing" in codes


def test_review_detects_key_item_provenance_and_ownership_gaps() -> None:
    broken = copy.deepcopy(_generated())
    node = next(item for item in broken["key_nodes"] if item.get("key_items"))
    item = node["key_items"][0]
    item.pop("key_item_provenance", None)
    item.pop("owner_type", None)
    item.pop("owner", None)
    item.pop("acquire_path", None)
    node["required_facts"] = ["现场留下一件不明物品。"]
    codes = _review_codes(broken)
    assert "item.prop_provenance_gap" in codes
    assert "item.owner_unclear" in codes

    # 角色物品与节点道具同名混用也要拦截。
    mixed = copy.deepcopy(_generated())
    mixed_item = next(
        item
        for node in mixed["key_nodes"]
        for item in node.get("key_items") or []
    )
    mixed_item["name"] = mixed["protagonist_profile"]["precious_item"]
    mixed_codes = _review_codes(mixed)
    assert "item.owner_unclear" in mixed_codes


def test_review_requires_reveal_setup_error() -> None:
    broken = copy.deepcopy(_generated())
    for plan_item in broken["foreshadowing_plan"]:
        plan_item["ops"] = [
            op
            for op in plan_item["ops"]
            if not (
                op["foreshadow_id"] == "fs_gm_truth"
                and op["op"] in {"plant", "advance"}
            )
        ]
    review = StoryReviewService().review_story(broken)
    issues = {
        item["code"]: item["severity"] for item in review["issues"]
    }
    assert issues.get("foreshadowing.payoff_without_setup") == "error"
    assert review["ok"] is False
    consistency = check_story_consistency(broken)
    codes = {item["code"] for item in consistency["issues"]}
    assert "foreshadowing.payoff_without_setup" in codes
    assert consistency["ok"] is False


def test_timeline_anchors_cover_multi_period_and_validate_numeric_time() -> None:
    broken = copy.deepcopy(_generated())
    nodes = broken["key_nodes"]
    nodes[0]["required_facts"] = [
        str(nodes[0]["required_facts"][0]) + " 第一夜 23:40 退潮时留下痕迹。"
    ]
    nodes[1]["required_facts"] = [
        str(nodes[1]["required_facts"][0]) + " 第二夜 01:20 涨潮后痕迹被冲走。"
    ]
    nodes[2]["required_facts"] = [
        str(nodes[2]["required_facts"][0]) + " 第二夜 01:20 旧夜的说法与现场冲突。"
    ]
    rebuilt = ensure_story_depth(copy.deepcopy(broken))
    anchors = rebuilt["timeline_anchors"]
    assert len(anchors) >= 2
    assert {anchor["label"] for anchor in anchors} >= {"第一夜", "第二夜"}
    assert any(anchor.get("day_index") == 2 for anchor in anchors)
    assert timeline_validation_issues(rebuilt) == []

    missing = copy.deepcopy(broken)
    missing["timeline_anchors"] = []
    missing_codes = {
        item["code"] for item in timeline_validation_issues(missing)
    }
    assert "timeline.anchors_missing" in missing_codes

    ambiguous = copy.deepcopy(_generated())
    ambiguous["key_nodes"][0]["required_facts"] = [
        str(ambiguous["key_nodes"][0]["required_facts"][0]) + " 退潮 23:40 有人来过。"
    ]
    ambiguous["timeline_anchors"] = [
        {
            "id": "anchor_1",
            "label": "旧夜",
            "time_text": "旧夜",
            "node_ids": [ambiguous["key_nodes"][0]["id"]],
            "order": 1,
            "day_index": 1,
            "clock_minutes": None,
        }
    ]
    ambiguous_codes = {
        item["code"] for item in timeline_validation_issues(ambiguous)
    }
    assert "timeline.tide_phase_ambiguity" in ambiguous_codes

    numeric = copy.deepcopy(_generated())
    numeric["timeline_anchors"] = [
        {
            "id": "anchor_1",
            "label": "第一夜",
            "time_text": "02:30",
            "node_ids": [numeric["key_nodes"][0]["id"]],
            "order": 1,
            "day_index": 1,
            "clock_minutes": 100,
        }
    ]
    numeric_issues = timeline_validation_issues(numeric)
    assert any(
        item["code"] == "timeline.anchor_numeric_mismatch"
        and item["severity"] == "error"
        for item in numeric_issues
    )
    # 确定性构建器从节点文本生成锚点，不应自相矛盾。
    assert build_timeline_anchors(rebuilt)


def test_review_detects_scene_info_overload() -> None:
    broken = copy.deepcopy(_generated())
    node = broken["key_nodes"][0]
    node["required_facts"] = [
        f"第 {index + 1} 条必须事实：现场痕迹与证词互相印证。"
        for index in range(6)
    ]
    codes = _review_codes(broken)
    assert "pacing.info_overload_per_scene" in codes
