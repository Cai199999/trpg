"""v4 Phase D0/D1：角色档案/弧光、事件图、幕序列、场景简报、伏笔结构。"""

from __future__ import annotations

from support import inline_character
from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import room_report
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_blueprint import (
    check_projection_drift,
    create_story_blueprint,
    project_blueprint_to_run_sheet,
    validate_blueprint,
)
from app.domain.story_depth import (
    DEPTH_PROFILE_FIELDS,
    ensure_story_depth,
    story_depth_report,
)
from app.domain.story_graph import normalize_generated_outline
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的码头只剩潮声。你下一步做什么？")
        return LLMResult(narration="潮水漫过石阶。你下一步做什么？")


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


def _generated_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            character=inline_character(),
        )
    )
    return room_id, profile


def test_generated_story_has_foundation_theme_world_and_character_arcs() -> None:
    sheet = _generated()
    assert sheet["controlling_idea"]
    assert sheet["dramatic_question"]
    assert sheet["tone_constraints"]["genre"]
    assert len(sheet["world_facts"]) >= 4
    assert all(item.get("immutable") in {True, False} for item in sheet["world_facts"])
    assert sheet["information_boundaries"]
    assert any(item["actor_id"] == "party" for item in sheet["information_boundaries"])
    assert sheet["protagonist_profile"]["name"] == "记者"
    assert sheet["protagonist_profile"]["desire"]
    assert sheet["character_arcs"]
    for npc in sheet["npcs"]:
        for field in DEPTH_PROFILE_FIELDS:
            assert npc.get(field) not in (None, "", [], {}), (npc["id"], field)
        assert npc["arc"]["acts"]
    for field in DEPTH_PROFILE_FIELDS:
        assert sheet["protagonist_profile"].get(field) not in (None, "", [], {}), field
    report = story_depth_report(sheet)
    assert report["controlling_idea_present"] is True
    assert report["dramatic_question_present"] is True
    assert report["character_profile_complete_rate"] == 1.0
    assert report["character_arc_count"] >= 3


def test_generated_event_graph_acts_sequences_and_scene_briefs() -> None:
    sheet = _generated()
    nodes = sheet["key_nodes"]
    node_ids = {node["id"] for node in nodes}
    events = sheet["event_graph"]
    assert len(events) == len(nodes)
    event_ids = {event["id"] for event in events}
    assert {event["node_id"] for event in events} == node_ids
    for event in events:
        assert event["action"]
        assert event["time"] and event["location"]
        assert event["actors"]
        assert set(event["cause_ids"]) <= event_ids
        assert set(event["effect_ids"]) <= event_ids
        assert event["knowledge_effect"]
    desire_events = sheet["desire_conflict_events"]
    assert {item["event_id"] for item in desire_events} == event_ids
    assert all(item["desire"] and item["conflict"] and item["event"] for item in desire_events)

    sequences = sheet["sequences"]
    assert sequences
    assert {nid for seq in sequences for nid in seq["node_ids"]} == node_ids
    assert all(seq["entering_value"] != seq["leaving_value"] for seq in sequences)
    acts = sheet["acts"]
    assert acts
    assert {nid for act in acts for nid in act["node_ids"]} == node_ids

    for node in nodes:
        card = node["scene_card"]
        assert card["scene_goal"]
        assert card["conflict"]
        assert card["entering_value"] and card["leaving_value"]
        assert card["character_briefs"]
        assert all(
            brief.get("npc_id") and brief.get("suppressed_pressure")
            for brief in card["character_briefs"]
        )
        assert isinstance(card["foreshadow_ops"], list)
        assert card["information_allowed"]
        assert "gm_truth" in card["information_forbidden"]

    report = story_depth_report(sheet)
    assert report["event_graph_node_coverage"] == 1.0
    assert report["event_graph_orphans"] == 0
    assert report["desire_conflict_coverage"] == 1.0
    assert report["scene_plan_coverage"] == 1.0


def test_generated_foreshadowing_records_have_lifecycle_and_scene_ops() -> None:
    sheet = _generated()
    records = sheet["foreshadowing_records"]
    assert len(records) >= 2
    truth_record = next(item for item in records if item["id"] == "fs_gm_truth")
    assert truth_record["tier"] == "strategic"
    assert truth_record["status"] == "planned"
    assert truth_record["setup_node"] in {node["id"] for node in sheet["key_nodes"]}
    assert truth_record["expected_payoff_node"] in {
        node["id"] for node in sheet["key_nodes"]
    }
    assert truth_record["operations"]
    assert {op["op"] for op in truth_record["operations"]} >= {"plant", "reveal"}
    plan_nodes = {item["node_id"] for item in sheet["foreshadowing_plan"]}
    assert truth_record["setup_node"] in plan_nodes
    # 场景卡上的 foreshadow_ops 与全局计划一致。
    by_node = {node["id"]: node for node in sheet["key_nodes"]}
    setup_ops = {
        op["foreshadow_id"]
        for op in by_node[truth_record["setup_node"]]["scene_card"]["foreshadow_ops"]
        if op["op"] == "plant"
    }
    assert "fs_gm_truth" in setup_ops
    report = story_depth_report(sheet)
    assert report["foreshadowing_record_count"] == len(records)
    assert report["foreshadowing_planned_count"] == len(records)


def test_story_depth_survives_blueprint_roundtrip_and_drift_check() -> None:
    sheet = _generated()
    blueprint = create_story_blueprint(sheet, source="generated", status="approved")
    projected = project_blueprint_to_run_sheet(blueprint)
    for key in (
        "controlling_idea",
        "dramatic_question",
        "tone_constraints",
        "world_facts",
        "information_boundaries",
        "protagonist_profile",
        "character_arcs",
        "event_graph",
        "desire_conflict_events",
        "acts",
        "sequences",
        "foreshadowing_records",
        "foreshadowing_plan",
    ):
        assert projected[key] == sheet[key], key
    assert all(
        item["scene_card"] == next(
            node["scene_card"]
            for node in sheet["key_nodes"]
            if node["id"] == item["id"]
        )
        for item in projected["key_nodes"]
    )
    assert check_projection_drift(blueprint, {**sheet, "blueprint": blueprint}) == []
    errors = [item for item in validate_blueprint(blueprint) if item["severity"] == "error"]
    assert errors == []


def test_normalize_generated_outline_fills_depth_fields_for_llm_outline() -> None:
    outline = {
        "case_facts": {
            "subject": "失踪者",
            "place": "旧灯塔",
            "item": "铜钥匙",
            "time_anchor": "昨夜",
            "motive": "掩盖旧案",
            "cause": "被转移到封闭地点",
        },
        "key_nodes": [
            {
                "id": "kn_01",
                "title": "入口",
                "links": [{"to": "kn_02", "kind": "clue"}],
                "required_facts": ["入口找到铜钥匙。"],
                "guidance": {"story": "检查入口。", "standard": "检查入口。"},
            },
            {
                "id": "kn_02",
                "title": "终点",
                "links": [],
                "required_facts": ["确认失踪者被转移。"],
                "guidance": {"story": "面对真相。", "standard": "面对真相。"},
            },
        ],
        "clues": [],
        "conclusions": [],
        "endings": [],
        "hook_events": [],
    }
    normalized = normalize_generated_outline(outline)
    assert normalized["controlling_idea"]
    assert normalized["event_graph"]
    assert len(normalized["event_graph"]) == 2
    assert normalized["desire_conflict_events"]
    assert normalized["sequences"]
    assert normalized["foreshadowing_records"]
    assert all(
        node["scene_card"].get("scene_goal")
        and node["scene_card"].get("character_briefs") == []
        for node in normalized["key_nodes"]
    )
    # 旧数据补字段是幂等的。
    again = ensure_story_depth(normalized)
    assert again["event_graph"] == normalized["event_graph"]
    assert again["character_arcs"] == normalized["character_arcs"]


def test_context_and_story_eval_expose_story_depth() -> None:
    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查码头",
            viewer_profile_id=profile["id"],
        )
    bible = context["story_bible"]
    assert bible["controlling_idea"]
    assert bible["dramatic_question"]
    assert bible["world_facts"]
    assert bible["protagonist_profile"]["desire"]
    node = context["world"]["current_node"]
    assert node["scene_card"]["scene_goal"]
    assert node["scene_card"]["character_briefs"]
    frame = context["scene_keyframe"]
    assert frame["character_briefs"]
    report = room_report(room_id)
    depth = report["observed"]["story_depth"]
    assert depth["event_graph_node_coverage"] == 1.0
    assert depth["character_profile_complete_rate"] == 1.0
    assert depth["scene_plan_coverage"] == 1.0
