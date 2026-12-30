"""14.8B 分层故事记忆：阶段划分/确定性摘要/LLM 版本替换/隔离/预算回归。"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace

from sqlalchemy import select

from support import inline_character

from app.application.context_service import ContextService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_generator_service import StoryGeneratorService
from app.application.story_memory_service import (
    StoryMemoryEnhancer,
    StoryMemoryService,
    _write_summary,
    collect_privacy_terms,
    list_summaries,
    rollback_stage_summary,
)
from app.config import settings
from app.domain.session_overlay import effective_run_sheet
from app.domain.story_memory import (
    LEVEL_BIG,
    LEVEL_GLOBAL,
    LEVEL_SMALL,
    STORY_MEMORY_SCHEMA_VERSION,
    active_scope,
    derive_stage_plan,
    render_big_stage_summary,
    render_global_summary,
    render_small_stage_summary,
    select_memory_layers,
    validate_llm_summary,
)
from app.infrastructure.db.models import Room, RoomCharacter, StoryMemorySummary
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session


def _generated_sheet(duration_min: int = 45) -> dict:
    return StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["urban_legend", "investigation", "dark"],
        difficulty="standard",
        duration_min=duration_min,
        adventure="海边的雾夜灯塔附近连续有人失踪，调查者需要查清真相",
        character=inline_character(),
        seed=5,
    )


def _new_room() -> tuple[int, dict]:
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["urban_legend", "investigation", "dark"],
            adventure="海边的雾夜灯塔附近连续有人失踪，调查者需要查清真相",
            character=inline_character(),
            time_target_min=45,
        )
    )
    return room_id, profile


def _played_room() -> tuple[GameService, int]:
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    service.act(created.session_id, "我撬开地下室铁门")
    return service, created.session_id


def test_stage_plan_derives_small_big_and_global_from_structure() -> None:
    sheet = _generated_sheet(45)
    nodes = [node for node in sheet["key_nodes"] if isinstance(node, dict)]
    assert len(nodes) >= 4
    first_id = str(nodes[0]["id"])
    second_id = str(nodes[1]["id"])
    state = {
        "current_node_id": second_id,
        "resolved_nodes": [first_id],
    }
    plan = derive_stage_plan(sheet, state, big_stage_span=3)
    assert plan["schema_version"] == STORY_MEMORY_SCHEMA_VERSION
    assert plan["scope"] == {"chain_id": "", "branch_id": ""}
    ids = [stage["node_id"] for stage in plan["small_stages"]]
    assert ids == [first_id, second_id]
    statuses = {stage["node_id"]: stage["status"] for stage in plan["small_stages"]}
    assert statuses[first_id] == "resolved"
    assert statuses[second_id] == "current"
    assert any(
        stage["status"] == "pending" for stage in plan["all_small_stages"]
    )
    future_ids = set(plan["future_node_ids"])
    assert first_id not in future_ids and second_id not in future_ids
    assert plan["future_node_titles"]
    expected_acts = len(sheet.get("acts") or []) or 1
    assert len(plan["big_stages"]) >= 1
    assert all(stage["act_id"] for stage in plan["small_stages"])
    assert len({stage["act_id"] for stage in plan["small_stages"]}) <= expected_acts


def test_deterministic_summary_fields_persistence_and_context_assembly() -> None:
    service, room_id = _played_room()
    rows = list_summaries(room_id=room_id, active_only=True)
    levels = {row["level"] for row in rows}
    assert {LEVEL_SMALL, LEVEL_BIG, LEVEL_GLOBAL} <= levels
    small = next(row for row in rows if row["level"] == LEVEL_SMALL)
    assert small["source"] == "deterministic"
    assert small["version"] >= 1
    assert small["evidence"]["node_id"]
    assert "turn_id" in small and small["turn_id"]
    assert "clue_ids" in small and "source_event_ids" in small
    global_row = next(row for row in rows if row["level"] == LEVEL_GLOBAL)
    assert "当前目标" in global_row["text"]
    assert global_row["redacted_count"] >= 0
    assert global_row["evidence"]["ending_ids"]

    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        context = ContextService(repo).build(session, room, "action", "继续", turn_id="t-mem")
    memory = context["memory"]
    assert "hierarchical" in memory
    hierarchy = memory["hierarchical"]
    assert hierarchy["schema_version"] == STORY_MEMORY_SCHEMA_VERSION
    assert hierarchy["global"]["level"] == LEVEL_GLOBAL
    assert hierarchy["small_stages"]
    assert hierarchy["big_stages"]
    assert hierarchy["turn"]["messages"] >= 1
    assert hierarchy["meta"]["scope"] == {"chain_id": "", "branch_id": ""}
    assert hierarchy["meta"]["chars"]["total"] >= 0
    assert memory["layers"]["small_stage"]["count"] >= 1
    assert memory["layers"]["big_stage"]["count"] >= 1
    assert memory["layers"]["global"]["present"] is True
    assert memory["layers"]["turn"]["budget_messages"] == settings.memory_turn_layer_messages
    assert "当前目标" in memory["summaries"][-1]["text"]
    assert context["context_meta"]["memory_hierarchical"] is True
    assert context["context_meta"]["memory_hierarchy"]["scope"] == {
        "chain_id": "",
        "branch_id": "",
    }
    assert context["context_meta"]["memory_hierarchy"]["sources"]
    # 权威线索账本仍保持一致；摘要证据中的线索均来自已发现线索。
    discovered = set(str(item) for item in (context["state"].get("clues") or []))
    for stage in hierarchy["small_stages"]:
        evidence = stage.get("evidence") or {}
        assert set(evidence.get("clue_ids") or []) <= discovered | set()
        assert evidence.get("node_id")


def test_llm_summary_failure_fallback_discard_and_versioned_replacement() -> None:
    service, room_id = _played_room()
    rows = list_summaries(room_id=room_id, active_only=True)
    small = next(row for row in rows if row["level"] == LEVEL_SMALL)
    level = small["level"]
    stage_id = small["stage_id"]
    chain_id = small["chain_id"]
    branch_id = small["branch_id"]
    deterministic_id = small["id"]
    deterministic_version = small["version"]

    def _failing(_payload):
        raise TimeoutError("llm timeout")

    failed = StoryMemoryService().enhance_stage_now(
        room_id,
        level,
        stage_id,
        chain_id=chain_id,
        branch_id=branch_id,
        llm_call=_failing,
    )
    assert failed["ok"] is False
    assert failed["fallback"] == "deterministic"
    assert failed["discarded_id"]
    active = [
        row
        for row in list_summaries(room_id=room_id, stage_id=stage_id)
        if row["status"] == "active"
    ]
    assert active[0]["id"] == deterministic_id
    assert active[0]["source"] == "deterministic"
    discarded = next(
        row
        for row in list_summaries(room_id=room_id, stage_id=stage_id)
        if row["status"] == "discarded"
    )
    assert "llm_error" in discarded["llm_error"]

    # 含秘密/未来节点的 LLM 输出被一致性门禁丢弃，不落明文。
    secret = "绝密暗线甲"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        character = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        assert character is not None
        sheet = dict(character.state_json or {})
        sheet["secret_line"] = secret
        character.state_json = sheet
        private_terms, _hidden = collect_privacy_terms(session, room)
        assert secret in private_terms
        plan = derive_stage_plan(
            effective_run_sheet(room.run_sheet_json or {}, room.state_json or {}),
            room.state_json or {},
        )
    future_title = (plan.get("future_node_titles") or ["未来节点"])[0]
    leaked = StoryMemoryService().enhance_stage_now(
        room_id,
        level,
        stage_id,
        chain_id=chain_id,
        branch_id=branch_id,
        llm_call=lambda _p: json.dumps(
            {"summary": f"角色提到{secret}，接下来会进入{future_title}。"},
            ensure_ascii=False,
        ),
    )
    assert leaked["ok"] is False
    assert "private_term_leak" in (leaked.get("reasons") or [])
    # 被拒绝输出文本不保存。
    rejected_rows = [
        row
        for row in list_summaries(room_id=room_id, stage_id=stage_id)
        if row["status"] == "discarded"
    ]
    assert all(secret not in row["text"] for row in rejected_rows)

    # 有效 LLM 摘要：版本化替换 active，前一个版本 superseded。
    valid_text = f"阶段记忆：已完成现场调查并确认关键线索。"
    enhanced = StoryMemoryService().enhance_stage_now(
        room_id,
        level,
        stage_id,
        chain_id=chain_id,
        branch_id=branch_id,
        llm_call=lambda _p: json.dumps(
            {"summary": valid_text, "clue_ids": []}, ensure_ascii=False
        ),
    )
    assert enhanced["ok"] is True
    assert enhanced["version"] >= deterministic_version + 1
    rows_after = list_summaries(room_id=room_id, stage_id=stage_id)
    active_after = [row for row in rows_after if row["status"] == "active"]
    assert len(active_after) == 1
    assert active_after[0]["source"] == "llm"
    assert active_after[0]["text"] == valid_text
    superseded = next(row for row in rows_after if row["id"] == deterministic_id)
    assert superseded["status"] == "superseded"

    # 上下文装配优先使用 LLM 摘要版本。
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        context = ContextService(repo).build(session, room, "action", "继续")
    stage_texts = [
        item["text"] for item in context["memory"]["hierarchical"]["small_stages"]
    ]
    assert valid_text in stage_texts
    assert context["memory"]["hierarchical"]["meta"]["sources"]["small"].count("llm") >= 1

    # 回滚到确定性版本后上下文恢复使用确定性摘要。
    with db_session() as session:
        restored = rollback_stage_summary(session, deterministic_id)
        assert restored is not None
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        context = ContextService(repo).build(session, room, "action", "继续")
    stage_texts = [
        item["text"] for item in context["memory"]["hierarchical"]["small_stages"]
    ]
    assert valid_text not in stage_texts
    assert any("【小阶段】" in text for text in stage_texts)


def test_validation_rejects_leaks_future_nodes_unknown_clues_and_length() -> None:
    base = dict(
        private_terms=["暗线秘密原文"],
        hidden_terms=["隐藏角色甲"],
        future_node_titles=["未来钟楼"],
        future_node_ids=["kn_09"],
        known_node_ids=["kn_01", "kn_02"],
        known_clue_ids=["clue_01"],
    )
    assert validate_llm_summary(
        "已调查灯塔密室并记录现场细节。",
        **base,
    )["ok"] is True
    assert "private_term_leak" in validate_llm_summary(
        "角色说出暗线秘密原文。", **base
    )["reasons"]
    assert "hidden_character_leak" in validate_llm_summary(
        "隐藏角色甲出现在现场。", **base
    )["reasons"]
    assert "future_node_title_leak" in validate_llm_summary(
        "下一步前往未来钟楼。", **base
    )["reasons"]
    assert "future_node_id_leak" in validate_llm_summary(
        "下一步前往 kn_09。", **base
    )["reasons"]
    assert "unknown_clue_id" in validate_llm_summary(
        "发现了 clue_99。", **base
    )["reasons"]
    assert "unknown_clue_ref" in validate_llm_summary(
        '{"summary":"已获得新线索。","clue_ids":["clue_99"]}', **base
    )["reasons"]
    assert "too_short" in validate_llm_summary("短", **base)["reasons"]
    assert "too_long" in validate_llm_summary(
        "长" * 600, **base, max_chars=100
    )["reasons"]
    good = validate_llm_summary(
        '{"summary":"已确认 clue_01 的内容并记录现场。","clue_ids":["clue_01"]}',
        **base,
    )
    assert good["ok"] is True and good["clue_ids"] == ["clue_01"]


def test_summary_redacts_secret_and_hidden_character_and_keeps_ledger_consistency() -> None:
    service, room_id = _played_room()
    secret = "绝密暗线乙不会出现在摘要里"
    hidden_name = "隐身调查员丙"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        character = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        assert character is not None
        sheet = dict(character.state_json or {})
        sheet["secret_line"] = secret
        sheet["background"] = "隐藏背景细节"
        sheet["name"] = hidden_name
        character.state_json = sheet
        character.story_injection = "none"
        state = dict(room.state_json or {})
        state["play_mode"] = "investigation"
        room.state_json = state
        service.repo.append_event(
            session,
            room,
            "narrative.completed",
            "table",
            "table",
            "ai",
            None,
            {"text": f"现场提到{secret}与{hidden_name}。"},
        )
        service.story_memory_service.update_room_memory(
            session, room, turn_id="t-privacy", schedule_async=False
        )
    rows = list_summaries(room_id=room_id)
    dumped = json.dumps(rows, ensure_ascii=False)
    assert secret not in dumped
    assert hidden_name not in dumped
    assert "隐藏背景细节" not in dumped
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        context = ContextService(repo).build(session, room, "action", "继续")
    memory_dump = json.dumps(
        context["memory"], ensure_ascii=False
    )
    assert secret not in memory_dump
    assert hidden_name not in memory_dump
    hierarchical = context["memory"]["hierarchical"]
    discovered = set(str(item) for item in (context["state"].get("clues") or []))
    for stage in hierarchical["small_stages"]:
        assert set((stage.get("evidence") or {}).get("clue_ids") or []) <= discovered


def test_branch_and_chain_memory_scope_isolation_and_rollback() -> None:
    service, room_id = _played_room()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        original_state = copy.deepcopy(room.state_json or {})
        original_sheet = copy.deepcopy(room.run_sheet_json or {})
    mainline_scope = active_scope(original_state)
    mainline_rows = [
        row for row in list_summaries(room_id=room_id, active_only=True)
        if row["branch_id"] == ""
        and row["chain_id"] == str(mainline_scope.get("chain_id") or "")
    ]
    assert mainline_rows

    # 进入动态分支作用域：写入分支记忆并模拟分支 LLM 摘要。
    branch_id = "branch__kn_02__1"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = copy.deepcopy(original_state)
        state["dynamic_branch"] = {
            "count": 1,
            "active": {
                "branch_id": branch_id,
                "anchor_node_id": state.get("current_node_id"),
                "node_ids": [state.get("current_node_id") or "kn_02"],
                "mode": "return",
                "depth": 1,
                "turns": 0,
            },
        }
        room.state_json = state
        service.story_memory_service.update_room_memory(
            session, room, turn_id="t-branch", schedule_async=False
        )
    branch_rows = [
        row for row in list_summaries(room_id=room_id, active_only=True)
        if row["branch_id"] == branch_id
    ]
    assert branch_rows
    branch_small = next(row for row in branch_rows if row["level"] == LEVEL_SMALL)
    enhanced = StoryMemoryService().enhance_stage_now(
        room_id,
        LEVEL_SMALL,
        branch_small["stage_id"],
        chain_id=str(mainline_scope.get("chain_id") or ""),
        branch_id=branch_id,
        llm_call=lambda _p: json.dumps(
            {"summary": "分支专用记忆：走入了临时新场景。", "clue_ids": []},
            ensure_ascii=False,
        ),
    )
    assert enhanced["ok"] is True

    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        branch_context = ContextService(repo).build(session, room, "action", "继续")
    branch_memory = branch_context["memory"]["hierarchical"]
    assert branch_memory["meta"]["scope"]["branch_id"] == branch_id
    branch_texts = [item["text"] for item in branch_memory["small_stages"]]
    assert any("分支专用记忆" in text for text in branch_texts)

    # 回滚/离开分支：主线只看到主线摘要，归档分支 LLM 摘要不泄漏。
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        room.state_json = copy.deepcopy(original_state)
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        mainline_context = ContextService(repo).build(session, room, "action", "继续")
    mainline_memory = mainline_context["memory"]["hierarchical"]
    assert mainline_memory["meta"]["scope"]["branch_id"] == ""
    assert mainline_memory["meta"]["scope"]["chain_id"] == str(
        mainline_scope.get("chain_id") or ""
    )
    mainline_texts = [item["text"] for item in mainline_memory["small_stages"]]
    assert all("分支专用记忆" not in text for text in mainline_texts)

    # 故事链作用域隔离：不同 chain_id 的摘要互不可见。
    chain_state = copy.deepcopy(original_state)
    chain_state["story_chains"] = {
        "schema_version": "story_chain.v1",
        "root_chain_id": "chain_root",
        "count": 1,
        "chains": {
            "chain_root": {
                "chain_id": "chain_root",
                "mode": "baseline",
                "status": "active",
                "depth": 0,
                "node_ids": [],
                "ending_ids": [],
            },
            "chain__1": {
                "chain_id": "chain__1",
                "mode": "persistent",
                "status": "active",
                "parent_chain_id": "chain_root",
                "root_chain_id": "chain_root",
                "depth": 1,
                "node_ids": [],
                "ending_ids": [],
            },
        },
    }
    assert active_scope(chain_state)["chain_id"] == "chain__1"
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        room.state_json = copy.deepcopy(chain_state)
        service.story_memory_service.update_room_memory(
            session, room, turn_id="t-chain", schedule_async=False
        )
    chain_rows = [
        row for row in list_summaries(room_id=room_id, active_only=True)
        if row["chain_id"] == "chain__1"
    ]
    assert chain_rows
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        chain_context = ContextService(repo).build(session, room, "action", "继续")
    assert (
        chain_context["memory"]["hierarchical"]["meta"]["scope"]["chain_id"]
        == "chain__1"
    )


def test_budget_selection_and_long_game_history_char_reduction(monkeypatch) -> None:
    small = [
        {
            "level": LEVEL_SMALL,
            "stage_id": f"small:{index}",
            "title": f"n{index}",
            "order": index,
            "text": "旧" * 80,
            "source": "deterministic",
            "evidence": {"clue_ids": []},
        }
        for index in range(4)
    ]
    big = [
        {
            "level": LEVEL_BIG,
            "stage_id": "big:act1",
            "title": "act1",
            "order": 0,
            "text": "大" * 100,
            "source": "deterministic",
        }
    ]
    global_summary = {
        "level": LEVEL_GLOBAL,
        "stage_id": "global",
        "text": "当前目标：" + "全" * 200,
        "source": "deterministic",
    }
    layers = select_memory_layers(
        global_summary=global_summary,
        big_summaries=big,
        small_summaries=small,
        small_budget=170,
        big_budget=100,
        global_budget=120,
        scope={"chain_id": "", "branch_id": ""},
    )
    assert [item["stage_id"] for item in layers["small_stages"]] == [
        "small:2",
        "small:3",
    ]
    assert layers["meta"]["trimmed"]["small"] == 2
    assert len(layers["big_stages"]) == 1
    assert len(layers["global"]["text"]) <= 120
    assert layers["meta"]["chars"]["total"] == (
        layers["meta"]["chars"]["small"]
        + layers["meta"]["chars"]["big"]
        + layers["meta"]["chars"]["global"]
    )
    assert layers["summary_items"][-1]["kind"] == LEVEL_GLOBAL
    assert layers["summary_items"][-1]["text"].startswith("当前目标")

    # 长局：真实跑 8 回合后对比分层记忆与旧版机械截断的历史字符量。
    service = GameService()
    created = service.create_session()
    service.start(created.session_id)
    for _ in range(8):
        service.act(created.session_id, "我四处看看")
    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, created.session_id)
        assert room is not None

        def _context_with(enabled: bool) -> dict:
            monkeypatch.setattr(
                settings, "story_memory_hierarchical_enabled", enabled
            )
            return ContextService(repo).build(
                session, room, "action", "继续", turn_id="t-token"
            )

        legacy = _context_with(False)
        hierarchical = _context_with(True)
        monkeypatch.setattr(settings, "story_memory_hierarchical_enabled", True)
    legacy_chars = len(json.dumps(legacy["messages"], ensure_ascii=False)) + len(
        json.dumps(legacy["memory"]["summaries"], ensure_ascii=False)
    )
    hierarchical_chars = len(
        json.dumps(hierarchical["messages"], ensure_ascii=False)
    ) + len(json.dumps(hierarchical["memory"]["summaries"], ensure_ascii=False))
    assert hierarchical_chars < legacy_chars
    assert hierarchical["memory"]["hierarchical"]["turn"]["messages"] <= 4
    assert "digest" not in json.dumps(
        hierarchical["messages"], ensure_ascii=False
    )
    # 权威状态/账本不因摘要层替换而改变。
    assert hierarchical["story_bible"] == legacy["story_bible"]
    assert hierarchical["world"]["discovered_clues"] == legacy["world"][
        "discovered_clues"
    ]
    assert [item.get("text") for item in hierarchical["required_facts"]] == [
        item.get("text") for item in legacy["required_facts"]
    ]
    # 旧版仍保持原有机械摘要行为。
    assert "hierarchical" not in legacy["memory"]


def test_async_schedule_is_registered_post_commit_and_non_blocking(monkeypatch) -> None:
    service, room_id = _played_room()
    scheduled: list[dict] = []
    monkeypatch.setattr(settings, "story_memory_llm_enabled", True)
    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(
        StoryMemoryEnhancer,
        "schedule",
        classmethod(lambda cls, *args, **kwargs: scheduled.append({"args": args, "kwargs": kwargs}) or {"scheduled": True}),
    )
    StoryMemoryEnhancer.clear(room_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        nodes = [
            node
            for node in ((room.run_sheet_json or {}).get("key_nodes") or [])
            if isinstance(node, dict) and node.get("id")
        ]
        current = str(state.get("current_node_id") or "")
        resolved = [str(item) for item in (state.get("resolved_nodes") or [])]
        next_node = next(
            (
                str(node["id"])
                for node in nodes
                if str(node["id"]) not in resolved and str(node["id"]) != current
            ),
            "",
        )
        if current and current not in resolved:
            resolved.append(current)
        state["resolved_nodes"] = resolved
        if next_node:
            state["current_node_id"] = next_node
        room.state_json = state
        result = service.story_memory_service.update_room_memory(
            session, room, turn_id="t-async"
        )
        # 尚未提交：后台调度不应在事务内发生。
        assert scheduled == []
    assert result["written"]
    assert scheduled
    assert all(item["args"][0] == room_id for item in scheduled)
