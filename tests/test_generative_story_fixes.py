"""生成式故事质量修复回归：能力匹配、线索模板、事实/世界书、钩子与终局选择。"""

from __future__ import annotations

import copy

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_graph import select_next_link
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.openai_compat import build_system_prompt


def _generated_custom() -> dict:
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


def test_generated_graph_capabilities_and_no_duplicate_links() -> None:
    sheet = _generated_custom()
    nodes = {node["id"]: node for node in sheet["key_nodes"]}
    for node in nodes.values():
        skills = {
            item.get("skill")
            for capability in node.get("recommended_capabilities") or []
            for item in capability.get("any_of") or []
        }
        # 生成节点既保留主技能，也接受通用调查能力，避免单一技能卡关。
        assert "investigation" in skills
        assert node.get("required_facts")
        targets = [link["to"] for link in node.get("links") or []]
        assert len(targets) == len(set(targets)), node["id"]
    branch_node = next(node for node in nodes.values() if len(node["links"]) == 2)
    assert any(link.get("fallback") for link in branch_node["links"])


def test_select_next_link_supports_fallback_without_duplicate_edges() -> None:
    node = {
        "links": [
            {"to": "kn_a", "keywords": ["调查"], "fallback": True},
            {"to": "kn_b", "keywords": ["询问"]},
        ]
    }
    assert select_next_link(node, {}, "success", "我随便看看")["to"] == "kn_a"
    assert select_next_link(node, {}, "success", "我调查现场")["to"] == "kn_a"
    assert select_next_link(node, {}, "success", "我询问知情者")["to"] == "kn_b"


def test_generated_clues_facts_worldbook_san_endings_and_hooks() -> None:
    sheet = _generated_custom()
    clues = sheet["clues"]
    assert len(clues) >= 3
    texts = [clue["text"] for clue in clues]
    assert len(set(texts)) == len(texts)
    assert all("找到了与" not in text for text in texts)
    assert all(clue.get("critical_detail") for clue in clues)
    referenced = {
        clue_id
        for conclusion in sheet.get("conclusions") or []
        for clue_id in conclusion.get("evidence_pool") or []
    }
    assert {clue["id"] for clue in clues} <= referenced
    assert sheet.get("worldbook")
    assert any(item["id"] == "wb_generated_important_person" for item in sheet["worldbook"])
    assert sheet.get("san_triggers")
    assert all(node.get("required_facts") for node in sheet["key_nodes"])
    endings = {ending["id"]: ending for ending in sheet["endings"]}
    assert all(ending.get("title") for ending in endings.values())
    explicit = [ending for ending in endings.values() if ending.get("choice")]
    assert len(explicit) >= 4
    assert endings["ending_failure"].get("guaranteed") is True
    branch_ids = [
        node["id"]
        for node in sheet["key_nodes"]
        if node["id"].startswith("kn_02")
    ]
    assert branch_ids
    person_hook = next(
        item for item in sheet["hook_events"] if item["field"] == "important_person"
    )
    assert set(person_hook["node_ids"]) == set(branch_ids)


def test_prompt_only_mentions_tools_available_in_ruleset_catalog() -> None:
    prompt = build_system_prompt(
        {
            "phase": "plan",
            "ruleset": {
                "id": "custom_d100",
                "tool_catalog": [
                    {"name": "check_skill", "description": "", "parameters": {}},
                    {"name": "resolve_node", "description": "", "parameters": {}},
                ],
            },
        }
    )
    assert "discover_clue" not in prompt
    assert "coc_hidden_check" not in prompt
    assert "form_conclusion" not in prompt
    assert "hook_action" not in prompt
    assert "只可调用当前工具目录列出的工具" in prompt

    coc_prompt = build_system_prompt(
        {
            "phase": "plan",
            "ruleset": {
                "id": "coc7e",
                "tool_catalog": [
                    {"name": "coc_check", "description": "", "parameters": {}},
                    {"name": "coc_hidden_check", "description": "", "parameters": {}},
                    {"name": "discover_clue", "description": "", "parameters": {}},
                    {"name": "resolve_node", "description": "", "parameters": {}},
                ],
            },
        }
    )
    assert "coc_hidden_check" in coc_prompt
    assert "discover_clue" in coc_prompt


def test_planned_unsupported_tools_are_filtered_before_execution() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            character={"source": "pregen", "id": "reporter"},
            tags=["urban_legend", "investigation", "dark"],
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    plan = LLMResult(
        narration="",
        tool_calls=[
            {"tool": "discover_clue", "args": {"clue_id": "clue_01"}},
            {"tool": "coc_hidden_check", "args": {"kind": "skill", "skill": "listen"}},
        ],
    )
    results, _ = service._execute_planned_tools(
        room_id, profile["id"], plan, "我调查现场", "turn_filter"
    )
    assert results == []
    events = service.get_events(room_id)
    assert not any(
        event["type"] == "system.message"
        and (event.get("payload") or {}).get("tool_error")
        for event in events
    )
    assert any(event["type"] == "plan.unsupported_tool" for event in events)


def test_generated_hook_events_trigger_for_reporter_backstory() -> None:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            character={"source": "pregen", "id": "reporter"},
            tags=["urban_legend", "investigation", "dark"],
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as db:
        room = service.repo.get_room(db, room_id)
        member = service.repo.get_member_by_profile(db, room_id, profile["id"])
        ruleset, pack = service._resolve_room_ruleset(db, room)
        ctx = service._tool_context(db, room, member, ruleset, pack)
        hook = next(
            item
            for item in ctx.run_sheet["hook_events"]
            if item["field"] == "important_person"
        )
        state = copy.deepcopy(dict(room.state_json or {}))
        triggered = service.tools._trigger_hook_events(
            ctx, str(hook["node_ids"][0]), state
        )
    assert any(item["field"] == "important_person" for item in triggered)


def test_terminal_explicit_choice_inference_selects_route() -> None:
    """自由文本明确选择终局路线时可推断出 choice 并选中对应结局。"""
    from app.domain.story_graph import (
        available_ending_choices,
        infer_ending_choice,
        select_ending,
    )

    sheet = _generated_custom()
    node = next(item for item in sheet["key_nodes"] if not item.get("links"))
    state = {
        "current_node_id": node["id"],
        "resolved_nodes": [item["id"] for item in sheet["key_nodes"] if item is not node],
        "clues": [clue["id"] for clue in sheet["clues"]],
        "node_beats": {node["id"]: 3},
        "flags": [],
    }

    assert available_ending_choices(sheet, state)
    choice = infer_ending_choice(sheet, state, "我选择离开这里")
    assert choice == "leave"
    ending = select_ending(sheet, state, "success", "我选择离开这里", choice=choice)
    assert ending is not None and ending["id"] == "ending_escape"
