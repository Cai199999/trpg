"""P2 内容深度：NPC 关系网、误导线索/证据组、主题化结局。"""

from __future__ import annotations

from support import inline_character
from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_eval_service import narrative_depth_report
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_graph import normalize_generated_outline
from app.infrastructure.db.models import Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨声落在门外。你下一步做什么？")
        return LLMResult(narration="冷风穿过走廊。你下一步做什么？")


def _generated() -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={
            "name": "记者",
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
            tags=["urban_legend", "investigation", "dark"],
            character=inline_character(),
        )
    )
    return room_id, profile


def test_generated_story_has_npc_relation_network_and_knowledge_tiers() -> None:
    sheet = _generated()
    npcs = sheet["npcs"]
    assert len(npcs) >= 2
    assert {npc["id"] for npc in npcs} >= {"informant", "witness"}
    by_id = {npc["id"]: npc for npc in npcs}
    assert by_id["informant"]["relations"][0]["npc_id"] == "witness"
    assert by_id["witness"]["relations"][0]["npc_id"] == "informant"
    assert all(npc.get("knowledge_tiers") for npc in npcs)
    assert all(npc.get("truth_ref") == "gm_generated_truth" for npc in npcs)
    # 两人的秘密/知识都从同一真相派生但口吻与隐瞒点不同。
    assert by_id["informant"]["secret"] != by_id["witness"]["secret"]
    assert "失踪并非意外" in by_id["informant"]["secret"]
    assert "见证人" in by_id["witness"]["secret"]

    report = narrative_depth_report(sheet)
    assert report["npc_count"] >= 2
    assert report["npc_relation_edges"] >= 2
    assert report["npc_knowledge_tier_count"] >= 2

    # 运行时上下文保留关系边与隐藏信息边界。
    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        context = ContextService(service.repo).build(
            session, room, "action", "我询问知情者", viewer_profile_id=profile["id"]
        )
    ctx_npcs = context["world"]["npcs"]
    assert {npc["id"] for npc in ctx_npcs} >= {"informant", "witness"}
    assert all(npc.get("relations") for npc in ctx_npcs)
    assert any(npc.get("truth_ref") for npc in ctx_npcs)


def test_generated_story_has_misleading_clue_and_independent_evidence_groups() -> None:
    sheet = _generated()
    clues = sheet["clues"]
    by_id = {clue["id"]: clue for clue in clues}
    assert all(clue.get("truth_status") for clue in clues)
    red = by_id["clue_red_herring"]
    assert red["truth_status"] == "misleading"
    assert red["clue_role"] == "red_herring"
    assert red["source_npc"] == "witness"
    assert red["source_note"]
    assert red["reveal_terms"]
    assert red["contradicts"] == ["concl_generated_source"]

    conclusions = {item["id"]: item for item in sheet["conclusions"]}
    true_conclusion = conclusions["concl_generated_source"]
    assert "clue_red_herring" not in true_conclusion["evidence_pool"]
    assert len(true_conclusion["evidence_groups"]) >= 2
    grouped_ids = {
        clue_id
        for group in true_conclusion["evidence_groups"]
        for clue_id in group["clue_ids"]
    }
    assert grouped_ids == set(true_conclusion["evidence_pool"])
    # 所有线索都有结论引用，误导线索只进入红鲱鱼结论。
    referenced = {
        clue_id
        for conclusion in sheet["conclusions"]
        for clue_id in conclusion.get("evidence_pool") or []
    }
    assert set(by_id) <= referenced
    assert "clue_red_herring" in conclusions["concl_generated_red_herring"]["evidence_pool"]

    report = narrative_depth_report(sheet)
    assert report["misleading_clue_count"] >= 1
    assert report["max_evidence_groups"] >= 2
    assert report["conclusion_with_evidence_groups"] == len(sheet["conclusions"])


def test_conclusion_formation_requires_independent_evidence_groups() -> None:
    room_id, profile = _generated_room()
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        # 使用固定 seed 的生成故事，确保 evidence_groups 里存在含 2 条线索的组。
        sheet = _generated()
        room.run_sheet_json = sheet
        clues = {item["id"]: item for item in sheet["clues"]}
        conclusion = next(
            item
            for item in sheet["conclusions"]
            if item["id"] == "concl_generated_source"
        )
        groups = conclusion["evidence_groups"]
        first_group = next(group for group in groups if len(group["clue_ids"]) >= 2)
        same_group_evidence = first_group["clue_ids"][:2]
        other_group = next(
            group
            for group in groups
            if group["id"] != first_group["id"]
            and group["clue_ids"]
        )
        cross_group_evidence = [
            first_group["clue_ids"][0],
            other_group["clue_ids"][0],
        ]
        state = dict(room.state_json or {})
        state["clues"] = sorted(
            set(same_group_evidence) | set(cross_group_evidence)
        )
        service.repo.update_state(session, room, state)
        member = service.repo.get_member_by_profile(session, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(session, room)
        ctx = service._tool_context(session, room, member, ruleset, pack)

        rejected = service.tools._handle_form_conclusion(
            ctx,
            {
                "conclusion_id": "concl_generated_source",
                "evidence_clue_ids": same_group_evidence,
            },
        )
        assert rejected["status"] == "insufficient"
        assert "来源过于单一" in rejected["reason"]

        formed = service.tools._handle_form_conclusion(
            ctx,
            {
                "conclusion_id": "concl_generated_source",
                "evidence_clue_ids": cross_group_evidence,
            },
        )
        assert formed["status"] == "formed"
        assert formed["conclusion"]["evidence_groups"]
        # 线索集合里应能识别这些来源组。
        assert clues[same_group_evidence[0]]["source_group"] == clues[same_group_evidence[1]]["source_group"]


def test_generated_endings_cover_thematic_axes_and_tradeoffs() -> None:
    sheet = _generated()
    endings = {item["id"]: item for item in sheet["endings"]}
    assert all(item.get("theme_axis") for item in endings.values())
    assert all(item.get("value_tradeoff") for item in endings.values())
    axes = {item["theme_axis"] for item in endings.values()}
    assert {"truth", "bond", "alliance", "self_preservation", "containment"} <= axes
    assert endings["ending_true"]["theme_axis"] == "truth"
    assert endings["ending_true"]["choice_requirements"]["truth_flag"] == "knows_generated_source"
    assert "trust:witness>=2" in endings["ending_ally"]["condition"]["any"]
    report = narrative_depth_report(sheet)
    assert report["ending_theme_axis_count"] >= 5


def test_normalize_generated_outline_fills_evidence_groups_and_clue_roles() -> None:
    outline = {
        "case_facts": {
            "subject": "失踪者",
            "place": "旧灯塔",
            "item": "铜钥匙",
            "time_anchor": "昨夜",
            "motive": "掩盖旧案",
            "cause": "被转移到封闭地点",
        },
        "clues": [
            {
                "id": "clue_a",
                "text": "旧灯塔找到铜钥匙。",
                "critical_detail": "铜钥匙与失踪者有关。",
                "source_group": "physical",
            },
            {
                "id": "clue_b",
                "text": "旧灯塔的纸页记录了转移路线。",
                "critical_detail": "纸页与失踪者有关。",
                "source_group": "document",
            },
        ],
        "conclusions": [
            {
                "id": "c1",
                "claim": "铜钥匙与转移路线记录相互印证，失踪者被转移到封闭地点。",
                "evidence_pool": ["clue_a", "clue_b"],
                "min_evidence": 2,
                "independent_groups": 2,
                "unlocks": ["knows_transfer"],
            }
        ],
    }
    normalized = normalize_generated_outline(outline)
    assert all(clue["truth_status"] for clue in normalized["clues"])
    assert all(clue["clue_role"] for clue in normalized["clues"])
    groups = normalized["conclusions"][0]["evidence_groups"]
    assert len(groups) == 2
    assert {group["id"] for group in groups} == {"gp_physical", "gp_document"}
    assert (
        normalized["conclusions"][0]["text"]
        == "铜钥匙与转移路线记录相互印证，失踪者被转移到封闭地点。"
    )
    assert normalized["conclusions"][0]["unlocks"] == {
        "flags": ["knows_transfer"]
    }
