"""故事链路层：基线根链、直接新链生成、迭代嵌套、玩法模式角色可见性与异步触发。"""

from __future__ import annotations

import pytest

import copy

from support import inline_character
from app.application.dynamic_branch_service import (
    DynamicBranchService,
    build_branch_context_snapshot,
)
from app.application.game_service import GameService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.story_chain_quality_service import (
    build_chain_quality_report,
    evaluate_chain_generation_candidate,
)
from app.application.profile_service import ProfileService
from app.domain.play_mode import character_for_llm, character_visibility_policy
from app.domain.story_chain import (
    CHAIN_MODE_BASELINE,
    CHAIN_MODE_PERSISTENT,
    CHAIN_STATUS_ACTIVE,
    CHAIN_STATUS_FAILED,
    CHAIN_STATUS_GENERATING,
    CHAIN_STATUS_ROLLED_BACK,
    CHAIN_STATUS_SUSPENDED,
    ROOT_CHAIN_ID,
    chain_context_payload,
    chain_view_payload,
    create_child_chain,
    get_chain,
    list_chains,
    register_baseline_chain,
    root_chain,
)
from app.domain.session_overlay import effective_run_sheet
from app.infrastructure.db.models import AgentJob, Room
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult
from sqlalchemy import select


class _QuietLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "start":
            return LLMResult(narration="雨夜里的灯塔亮着微光。你下一步做什么？")
        if context.get("phase") == "ending":
            return LLMResult(narration="潮声退去，故事在灯塔下收束。")
        return LLMResult(narration="风从走廊尽头吹来。你下一步做什么？")



@pytest.fixture(autouse=True)
def _disable_story_chain_llm_rubric(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "story_chain_quality_llm_enabled", False)

def _profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _generated_room(profile: dict, *, play_mode: str = "investigation") -> int:
    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            play_mode=play_mode,
            character=inline_character(),
        )
    )


def _ctx(service: GameService, room_id: int, profile_id: int):
    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


# ---- 领域层 ----

def test_story_chain_baseline_and_child_inheritance() -> None:
    state: dict = {}
    root = register_baseline_chain(
        state,
        play_mode="investigation",
        story_instance_id="inst_1",
        blueprint_version=1,
        title="雾港",
        summary="基线故事摘要",
        node_ids=["kn_01", "kn_02"],
        ending_ids=["ending_true"],
        quality_report={"passed": True},
    )
    assert root["chain_id"] == ROOT_CHAIN_ID
    assert root["mode"] == CHAIN_MODE_BASELINE
    assert root["role_visibility_policy"] == "hidden"

    child = create_child_chain(
        state,
        parent_chain_id=ROOT_CHAIN_ID,
        mode=CHAIN_MODE_PERSISTENT,
        play_mode="roleplay",  # 子链应继承父链模式与历史可见性策略
        summary="转向码头",
        trigger={"reason": "host_trigger", "evidence": "玩家原话"},
    )
    assert child is not None
    assert child["parent_chain_id"] == ROOT_CHAIN_ID
    assert child["depth"] == 1
    assert child["play_mode"] == "investigation"
    assert child["role_visibility_policy"] == "hidden"
    assert child["status"] == CHAIN_STATUS_GENERATING

    nested = create_child_chain(
        state,
        parent_chain_id=child["chain_id"],
        mode=CHAIN_MODE_PERSISTENT,
        summary="嵌套子链",
    )
    assert nested is not None and nested["depth"] == 2
    context = chain_context_payload(state, child["chain_id"])
    assert context["chain"]["parent_chain_id"] == ROOT_CHAIN_ID
    assert context["parent"]["chain_id"] == ROOT_CHAIN_ID
    assert any(item["chain_id"] == nested["chain_id"] for item in context["children"])
    view = chain_view_payload(state)
    assert view["root_chain_id"] == ROOT_CHAIN_ID
    assert len(view["chains"]) == 3

    # 超过深度上限时拒绝
    too_deep = create_child_chain(
        {"story_chains": copy.deepcopy(state["story_chains"])},
        parent_chain_id=nested["chain_id"],
        mode=CHAIN_MODE_PERSISTENT,
        summary="超深",
        max_depth=2,
    )
    assert too_deep is None


def test_role_visibility_projection_by_play_mode() -> None:
    sheet = {
        "name": "林记者",
        "occupation": "记者",
        "skills": {"spot_hidden": 60},
        "background": "曾调查过海港失踪案",
        "secret_line": "其实是走私集团的线人",
        "important_person": "失踪的哥哥",
        "precious_item": "母亲留下的怀表",
    }
    assert character_visibility_policy("investigation") == "hidden"
    assert character_visibility_policy("roleplay", "story_agent") == "visible"
    assert character_visibility_policy("roleplay", "kp") == "hidden"
    hidden = character_for_llm(
        sheet, play_mode="investigation", story_injection="story_agent"
    )
    for field in (
        "background",
        "secret_line",
        "important_person",
        "precious_item",
    ):
        assert field not in hidden
    assert hidden["name"] == "林记者"
    assert hidden["skills"] == {"spot_hidden": 60}

    visible = character_for_llm(
        sheet, play_mode="roleplay", story_injection="story_agent"
    )
    assert visible["important_person"] == "失踪的哥哥"
    assert visible["secret_line"] == "其实是走私集团的线人"

    # 对局主持上下文统一投影：调查模式即使旧数据 story_injection=story_agent 也强制隐藏。
    from app.application.context_service import ContextService

    class _RoomCharacter:
        story_injection = "story_agent"

    host_hidden = ContextService.character_for_story_context(
        _RoomCharacter(), sheet, play_mode="investigation"
    )
    for field in (
        "background",
        "secret_line",
        "important_person",
        "precious_item",
    ):
        assert field not in host_hidden
    host_visible = ContextService.character_for_story_context(
        _RoomCharacter(), sheet, play_mode="roleplay"
    )
    assert host_visible["secret_line"] == "其实是走私集团的线人"

    # 分支/新链 Agent 快照：调查模式完全不序列化角色钩子与背景。
    run_sheet = {
        "title": "灯塔",
        "premise": "雾港悬疑。",
        "gm_truth": "守塔人篡改了潮汐表。",
        "protagonist_profile": {
            "name": "林记者",
            "desire": "寻找失踪的哥哥",
            "flaw": "过度执着",
        },
        "character_arcs": [{"name": "林记者", "arc": "面对母亲怀表的真相"}],
        "hook_events": [
            {"id": "h1", "title": "哥哥的来信", "description": "信里夹着怀表照片"}
        ],
    }
    hidden_snapshot = build_branch_context_snapshot(
        run_sheet=run_sheet,
        state={"clues": [], "play_mode": "investigation"},
        current_node={"id": "kn_01", "title": "旧码头", "summary": "潮声"},
        player_action="去码头看看",
        anchor_node_id="kn_01",
        return_to="kn_02",
        branch_mode="fork",
    )
    assert hidden_snapshot["play_mode"] == "investigation"
    assert hidden_snapshot["character_info"] == {
        "visibility": "hidden",
        "included": False,
    }
    serialized = str(hidden_snapshot)
    assert "林记者" not in serialized
    assert "失踪的哥哥" not in serialized
    assert "怀表" not in serialized
    assert "调查模式" in hidden_snapshot["play_mode_guidance"]

    visible_snapshot = build_branch_context_snapshot(
        run_sheet=run_sheet,
        state={"clues": [], "play_mode": "roleplay"},
        current_node={"id": "kn_01", "title": "旧码头", "summary": "潮声"},
        player_action="去码头看看",
        anchor_node_id="kn_01",
        return_to="kn_02",
        branch_mode="fork",
    )
    assert visible_snapshot["character_info"]["visibility"] == "visible"
    assert visible_snapshot["character_info"]["protagonist_profile"]["name"] == "林记者"
    assert visible_snapshot["character_info"]["hook_events"][0]["title"] == "哥哥的来信"


def test_chain_quality_candidate_blocks_placeholder_and_hidden_character_leak() -> None:
    run_sheet = {
        "title": "灯塔",
        "gm_truth": "守塔人周守义篡改了潮汐记录表。",
        "npcs": [{"id": "npc_a", "secret": "周守义改接了延时装置"}],
    }
    clean = evaluate_chain_generation_candidate(
        play_mode="investigation",
        run_sheet=run_sheet,
        nodes=[
            {
                "title": "码头暗线",
                "summary": "你们转向码头查问灯油去向。",
                "guidance": "询问力工",
            }
        ],
        hidden_character_terms=["失踪的哥哥", "母亲留下的怀表"],
    )
    assert clean["passed"] is True
    placeholder = evaluate_chain_generation_candidate(
        play_mode="investigation",
        run_sheet=run_sheet,
        nodes=[
            {
                "title": "旧地点",
                "summary": "你们来到「核心现场」继续调查。",
                "guidance": "继续",
            }
        ],
    )
    assert placeholder["passed"] is False
    assert "story_chain.placeholder" in placeholder["failed_codes"]
    leak = evaluate_chain_generation_candidate(
        play_mode="investigation",
        run_sheet=run_sheet,
        nodes=[
            {
                "title": "怀表",
                "summary": "调查员想起母亲留下的怀表，想起失踪的哥哥。",
                "guidance": "继续",
            }
        ],
        hidden_character_terms=["失踪的哥哥", "母亲留下的怀表"],
    )
    assert leak["passed"] is False
    assert "story_chain.secret_leak" in leak["failed_codes"]


# ---- 基线登记 / 视图 ----

def test_baseline_chain_registered_on_generated_story_start(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)
    profile = _profile()
    room_id = _generated_room(profile, play_mode="investigation")
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        raw_state = dict(room.state_json or {})
        sheet = dict(room.run_sheet_json or {})
    root = root_chain(raw_state)
    assert root is not None
    assert root["chain_id"] == ROOT_CHAIN_ID
    assert root["mode"] == CHAIN_MODE_BASELINE
    assert root["status"] == CHAIN_STATUS_ACTIVE
    assert root["play_mode"] == "investigation"
    assert root["role_visibility_policy"] == "hidden"
    assert root["node_ids"] == [
        str(item.get("id"))
        for item in (sheet.get("key_nodes") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    assert root["quality_report"].get("passed") is True
    view = service.get_session(room_id, profile_id=profile["id"])
    chain_view = view.state.get("story_chains")
    assert isinstance(chain_view, dict)
    assert chain_view.get("root_chain_id") == ROOT_CHAIN_ID
    assert chain_view["chains"][0]["play_mode"] == "investigation"
    assert chain_view["chains"][0]["role_visibility_policy"] == "hidden"


# ---- 新链 / 嵌套 / 质量审查 ----

def test_fork_chain_lifecycle_quality_report_and_nesting(monkeypatch) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    profile = _profile()
    room_id = _generated_room(profile, play_mode="investigation")
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])

    calls = {"count": 0}

    def fake_plan(self, **kwargs):
        calls["count"] += 1
        mode = kwargs.get("branch_mode")
        if mode == "ending":
            return {
                "nodes": [],
                "new_clues": [],
                "ending": {
                    "title": "雾港新局",
                    "summary": "新走向在码头收束，旧案留在身后。",
                    "epilogue": "晨雾散去。",
                },
                "source": "branch_agent",
                "model": "fake-branch",
                "usage": {"total_tokens": 40},
            }
        if mode == "continue":
            return {
                "nodes": [
                    {
                        "title": "货栈暗门",
                        "summary": "暗门后堆着未登记的灯油桶。",
                        "guidance": "检查灯油桶。",
                    }
                ],
                "new_clues": [],
                "ending": None,
                "source": "branch_agent",
                "model": "fake-branch",
                "usage": {"total_tokens": 30},
            }
        return {
            "nodes": [
                {
                    "title": (
                        "嵌套新线"
                        if kwargs.get("existing_nodes")
                        else "港口暗线"
                    ),
                    "summary": "你们转向码头调查新的方向。",
                    "guidance": "沿新方向调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {"total_tokens": 20},
        }

    monkeypatch.setattr(DynamicBranchService, "plan_branch", fake_plan)
    view = service.start_fork_branch(
        room_id, "改查码头走私线", profile_id=profile["id"]
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    chains = list_chains(state)
    child = next(item for item in chains if item.get("chain_id") != ROOT_CHAIN_ID)
    assert child["mode"] == CHAIN_MODE_PERSISTENT
    assert child["parent_chain_id"] == ROOT_CHAIN_ID
    assert child["depth"] == 1
    assert child["play_mode"] == "investigation"
    assert child["status"] == CHAIN_STATUS_ACTIVE
    first_node_id = str(state.get("current_node_id") or "")
    assert first_node_id in child["node_ids"]

    # 在新走向节点上嵌套开启子链：父分支挂起，链树深度递增。
    service.start_fork_branch(
        room_id, "在这条新线上再分出一条暗线", profile_id=profile["id"]
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        nested_state = dict(room.state_json or {})
    nested_chains = list_chains(nested_state)
    grandchild = next(
        item
        for item in nested_chains
        if item.get("parent_chain_id") == child["chain_id"]
    )
    assert grandchild["depth"] == 2
    parent_after_nest = get_chain(nested_state, child["chain_id"])
    assert parent_after_nest is not None
    assert parent_after_nest["status"] == CHAIN_STATUS_SUSPENDED
    assert nested_state["dynamic_branch"]["suspended"]

    # 回滚嵌套子链：恢复父新走向与父链 active。
    service.rollback_fork_branch(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        after_rollback = dict(room.state_json or {})
    rolled = get_chain(after_rollback, grandchild["chain_id"])
    assert rolled is not None and rolled["status"] == CHAIN_STATUS_ROLLED_BACK
    from app.application.story_chain_eval_platform import list_evaluations

    rollback_evals = list_evaluations(
        room_id=room_id, chain_id=grandchild["chain_id"]
    )
    assert any(
        item["source"] == "runtime_rollback" and item["passed"] is True
        for item in rollback_evals
    )
    restored_parent = get_chain(after_rollback, child["chain_id"])
    assert restored_parent is not None
    assert restored_parent["status"] == CHAIN_STATUS_ACTIVE
    from app.domain.dynamic_branch import active_branch

    restored_active = active_branch(after_rollback)
    assert restored_active is not None
    assert restored_active["chain_id"] == child["chain_id"]
    assert after_rollback["current_node_id"] == first_node_id

    # 续写并收束父新走向：链完成并写入质量报告。
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx, "resolve_node", {"node_id": first_node_id, "outcome": "success"}
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    second_id = result["result"]["next"]
    service.end_fork_branch(room_id, "收束新走向", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        final_state = dict(room.state_json or {})
    ended_chain = get_chain(final_state, child["chain_id"])
    assert ended_chain is not None
    assert ended_chain["status"] == "ended"
    assert ended_chain["ending_id"].startswith("ending_branch__")
    assert second_id in ended_chain["node_ids"]
    quality = ended_chain["quality_report"]
    assert isinstance(quality, dict)
    assert quality.get("passed") is True, quality
    events = [event["type"] for event in service.get_events(room_id)]
    assert "story.chain.created" in events
    assert "story.chain.completed" in events
    assert "story.chain.quality_failed" not in events
    from app.application.story_chain_eval_platform import list_evaluations

    runtime_evals = list_evaluations(room_id=room_id, chain_id=child["chain_id"])
    assert runtime_evals
    assert runtime_evals[0]["passed"] is True
    assert runtime_evals[0]["source"] == "runtime"
    assert runtime_evals[0]["play_mode"] == "investigation"
    from app.application.story_chain_eval_platform import evaluate_room_chain

    room_chain_eval = evaluate_room_chain(
        room_id, child["chain_id"], use_llm=False, persist=False
    )
    assert room_chain_eval["passed"] is True, room_chain_eval


def test_placeholder_chain_candidate_is_blocked_with_quality_event(monkeypatch) -> None:
    from app.config import settings
    from app.domain.errors import GameError

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    profile = _profile()
    room_id = _generated_room(profile)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])

    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "旧地点",
                    "summary": "你们来到「核心现场」继续调查。",
                    "guidance": "继续调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    try:
        service.start_fork_branch(room_id, "转向新方向", profile_id=profile["id"])
        raise AssertionError("应拒绝占位模板新链")
    except GameError as exc:
        assert exc.code == "BRANCH_FORK_FAILED"
        assert "质量审查" in exc.message
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    assert all(
        item.get("mode") == CHAIN_MODE_BASELINE for item in list_chains(state)
    )
    events = service.get_events(room_id)
    assert any(
        event["type"] == "story.chain.quality_failed"
        for event in events
    )
    from app.application.story_chain_eval_platform import list_evaluations

    generation_evals = list_evaluations(room_id=room_id)
    assert any(
        item["source"] == "runtime_generation"
        and item["passed"] is False
        and "story_chain.placeholder" in item["hard_gate_failed"]
        for item in generation_evals
    )


# ---- 主持触发 + 异步任务 ----

def test_host_trigger_enqueues_async_chain_job_and_worker_activates_chain(
    monkeypatch,
) -> None:
    from app.config import settings
    from app.application.agent_job_service import AgentJobWorker

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    profile = _profile()
    room_id = _generated_room(profile, play_mode="investigation")
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        anchor_id = str(state.get("current_node_id") or "")
        state["node_beats"] = {anchor_id: 1}
        service.repo.update_state(session, room, state)

    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "码头暗线",
                    "summary": "你们转向码头调查灯油走私线。",
                    "guidance": "询问码头力工。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {"total_tokens": 25},
        },
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "propose_story_chain",
            {
                "action": "转向码头调查灯油走私线",
                "reason": "玩家明确放弃灯塔旧线",
                "evidence": "玩家说不再追查灯塔",
            },
        )
    finally:
        db.__exit__(None, None, None)
    assert result["ok"] is True, result
    payload = result["result"]
    assert payload["queued"] is True
    assert payload["status"] == "generating"
    assert payload["play_mode"] == "investigation"
    chain_id = payload["chain_id"]
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        job = session.scalar(
            select(AgentJob).where(
                AgentJob.room_id == room_id,
                AgentJob.kind == "story_chain_generate",
            )
        )
    pending_chain = get_chain(state, chain_id)
    assert pending_chain is not None
    assert pending_chain["status"] == CHAIN_STATUS_GENERATING
    assert pending_chain["parent_chain_id"] == ROOT_CHAIN_ID
    assert pending_chain["role_visibility_policy"] == "hidden"
    assert job is not None and job.kind == "story_chain_generate"
    assert job.payload_json.get("chain_id") == chain_id
    events_before = [event["type"] for event in service.get_events(room_id)]
    assert "story.chain.triggered" in events_before

    # 当前回合不被阻塞：仍停留在原节点，等待后台 Worker。
    assert state["current_node_id"] == anchor_id

    worker = AgentJobWorker()
    assert worker.run_once() is True
    with db_session() as session:
        room = session.get(Room, room_id)
        final_state = dict(room.state_json or {})
        job_after = session.get(AgentJob, job.id)
    ready_chain = get_chain(final_state, chain_id)
    assert ready_chain is not None
    assert ready_chain["status"] == CHAIN_STATUS_ACTIVE
    assert ready_chain["node_ids"]
    assert ready_chain["play_mode"] == "investigation"
    assert ready_chain["role_visibility_policy"] == "hidden"
    assert ready_chain["title"] == "码头暗线"
    assert str(final_state.get("current_node_id") or "").startswith("dynamic__")
    assert job_after is not None and job_after.status == "done"
    events_after = [event["type"] for event in service.get_events(room_id)]
    assert "story.chain.ready" in events_after


def test_failed_async_chain_job_marks_chain_failed_explicitly(monkeypatch) -> None:
    from app.config import settings
    from app.application.story_chain_job_service import process_story_chain_job

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    profile = _profile()
    room_id = _generated_room(profile)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: (_ for _ in ()).throw(RuntimeError("上游失败")),
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "propose_story_chain",
            {"action": "开启失败的新线", "reason": "测试"},
        )
    finally:
        db.__exit__(None, None, None)
    chain_id = result["result"]["chain_id"]
    try:
        process_story_chain_job(
            {
                "room_id": room_id,
                "chain_id": chain_id,
                "action": "开启失败的新线",
                "profile_id": profile["id"],
                "nested": False,
                "turn_id": "t-fail",
            }
        )
        raise AssertionError("应失败")
    except Exception:
        pass
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    failed_chain = get_chain(state, chain_id)
    assert failed_chain is not None
    assert failed_chain["status"] == CHAIN_STATUS_FAILED
    assert failed_chain["quality_report"].get("passed") is False
    events = [event["type"] for event in service.get_events(room_id)]
    assert "story.chain.failed" in events
    from app.application.story_chain_eval_platform import list_evaluations

    failed_evals = list_evaluations(room_id=room_id, chain_id=chain_id)
    assert any(
        item["source"] == "runtime_failed"
        and item["passed"] is False
        and "story_chain.generation_failed" in item["hard_gate_failed"]
        for item in failed_evals
    )


# ---- 测试/质量中台集成 ----

def _chain_eval_bundle() -> dict:
    node = {
        "id": "dynamic__kn_01__1",
        "kind": "dynamic",
        "title": "码头暗线",
        "summary": "你们转向码头调查灯油去向。",
        "guidance": "询问码头力工。",
        "required_facts": [],
        "key_items": [],
        "links": [],
    }
    base_sheet = {
        "case_facts": {"subject": "周守义", "place": "浮标礁"},
        "clues": [{"id": "clue_1", "text": "磁带日期被剪掉"}],
        "endings": [{"id": "ending_true"}],
        "npcs": [{"id": "npc_a", "secret": "周守义改接了延时装置"}],
        "key_nodes": [
            {"id": "kn_01", "title": "旧码头", "links": [{"to": "kn_02"}]},
            {"id": "kn_02", "title": "原主线后续", "links": []},
        ],
    }
    after_sheet = {
        **base_sheet,
        "key_nodes": [
            *base_sheet["key_nodes"],
            node,
        ],
        "endings": [
            {"id": "ending_true"},
            {
                "id": "ending_branch__chain_eval_1",
                "kind": "generated",
                "title": "雾港新局",
                "summary": "新走向在码头收束为新结局。",
            },
        ],
        "clues": [
            *base_sheet["clues"],
            {
                "id": "branch_clue__b__1",
                "text": "货栈里有未登记的灯油签收单。",
                "origin": "branch",
                "branch_id": "chain_eval_1",
                "source_node_id": "dynamic__kn_01__1",
            },
        ],
    }
    record = {
        "branch_id": "chain_eval_1",
        "chain_id": "chain_eval_1",
        "mode": "ending",
        "status": "ended",
        "anchor_node_id": "kn_01",
        "node_ids": ["dynamic__kn_01__1"],
        "archived_path": [{"id": "kn_02", "title": "原主线后续"}],
        "archived_from_node_id": "kn_02",
        "branch_facts": [
            {
                "id": "branch_clue__b__1",
                "kind": "clue",
                "title": "灯油签收单",
                "text": "货栈里有未登记的灯油签收单。",
                "origin": "branch",
                "branch_id": "chain_eval_1",
                "source_node_id": "dynamic__kn_01__1",
                "discovered": True,
            }
        ],
        "summary": "新走向在码头收束为新结局。",
        "ending_id": "ending_branch__chain_eval_1",
        "depth": 1,
        "turns": 1,
        "max_nodes": 5,
        "max_turns": 5,
        "tokens_used": 100,
        "token_budget": 1000,
    }
    return {
        "chain_id": "chain_eval_1",
        "parent_chain_id": ROOT_CHAIN_ID,
        "depth": 1,
        "mode": "ending",
        "play_mode": "investigation",
        "nodes": [node],
        "events": [
            {"type": "story.branch.entered", "branch_id": "chain_eval_1"},
            {"type": "story.node.generated", "node_id": "dynamic__kn_01__1"},
            {"type": "story.branch.exited", "branch_id": "chain_eval_1"},
        ],
        "base_sheet": base_sheet,
        "after_sheet": after_sheet,
        "before_state": {
            "clues": ["clue_1"],
            "resolved_nodes": ["kn_01"],
            "ending_id": "",
            "current_node_id": "kn_01",
        },
        "after_state": {
            "clues": ["clue_1", "branch_clue__b__1"],
            "resolved_nodes": ["kn_01", "dynamic__kn_01__1"],
            "ending_id": "ending_branch__chain_eval_1",
            "current_node_id": "dynamic__kn_01__1",
        },
        "branch_record": record,
        "branch_facts": record["branch_facts"],
    }


def test_story_chain_evaluation_platform_api_summary_and_room_eval(
    client, monkeypatch
) -> None:
    from app.config import settings

    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)
    # 子中台注册
    subplatforms = client.get("/api/v1/quality-platform/subplatforms").json()
    ids = [item["id"] for item in subplatforms["items"]]
    assert "story_chain_evaluation" in ids
    registry_item = next(
        item for item in subplatforms["items"] if item["id"] == "story_chain_evaluation"
    )
    assert registry_item["api_prefix"] == "/api/v1/quality-platform/story-chain-evaluations"

    # POST 评测并持久化
    response = client.post(
        "/api/v1/quality-platform/story-chain-evaluations",
        json={**_chain_eval_bundle(), "use_llm": False, "room_id": 999},
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["passed"] is True, report
    assert report["schema_version"] == "story_chain_evaluation.v1"
    assert report["chain_id"] == "chain_eval_1"
    assert report["mode"] == "ending"
    assert report["play_mode"] == "investigation"
    assert report["role_visibility_policy"] == "hidden"
    assert report["evaluation_id"] > 0

    detail = client.get(
        f"/api/v1/quality-platform/story-chain-evaluations/{report['evaluation_id']}"
    )
    assert detail.status_code == 200
    assert detail.json()["chain_id"] == "chain_eval_1"

    listing = client.get(
        "/api/v1/quality-platform/story-chain-evaluations?room_id=999&limit=10"
    ).json()
    assert listing["summary"]["total"] >= 1
    assert any(
        item["evaluation_id"] == report["evaluation_id"]
        for item in listing["items"]
    )
    summary = client.get("/api/v1/quality-platform/summary").json()
    assert "story_chain_evaluations" in summary
    assert summary["story_chain_evaluations"]["total"] >= 1
    assert summary["story_chain_evaluations"]["by_play_mode"]["investigation"]["total"] >= 1

    # 房间基线根链评测
    profile = _profile()
    room_id = _generated_room(profile, play_mode="investigation")
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    room_eval = client.post(
        f"/api/v1/quality-platform/story-chain-evaluations/rooms/{room_id}",
        json={"use_llm": False},
    )
    assert room_eval.status_code == 200, room_eval.text
    room_report = room_eval.json()
    assert room_report["mode"] == "baseline"
    assert room_report["play_mode"] == "investigation"
    assert room_report["role_visibility_policy"] == "hidden"
    assert room_report["evaluation_id"] > 0
    room_listing = client.get(
        f"/api/v1/quality-platform/story-chain-evaluations?room_id={room_id}"
    ).json()
    assert any(
        item["mode"] == "baseline"
        and item["source"] == "runtime"
        for item in room_listing["items"]
    )


def test_story_chain_toggle_defaults_settings_and_gates(monkeypatch) -> None:
    from app.config import settings
    from app.domain.errors import GameError
    from app.domain.story_chain import (
        STORY_CHAIN_SETTING_KEY,
        story_chain_enabled,
    )

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)

    # 默认值：预设关闭；生成式调查开启；生成式饰演策略关闭（14.10）。
    assert story_chain_enabled({"story_source": "preset"}) is False
    assert (
        story_chain_enabled(
            {"story_source": "generated", "play_mode": "investigation"}
        )
        is True
    )
    assert (
        story_chain_enabled({"story_source": "generated", "play_mode": "roleplay"})
        is False
    )
    assert (
        story_chain_enabled(
            {
                "story_source": "generated",
                "play_mode": "roleplay",
                "settings": {STORY_CHAIN_SETTING_KEY: True},
            }
        )
        is False
    )
    assert (
        story_chain_enabled(
            {"story_source": "preset", "settings": {STORY_CHAIN_SETTING_KEY: True}}
        )
        is True
    )
    assert (
        story_chain_enabled(
            {
                "story_source": "generated",
                "play_mode": "investigation",
                "settings": {STORY_CHAIN_SETTING_KEY: False},
            }
        )
        is False
    )

    # 生成式房间默认开启；关闭后拦截主持触发与新走向开启。
    profile = _profile()
    room_id = _generated_room(profile)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    assert service.room_settings(room_id, profile["id"])["story_chain_enabled"] is True
    assert (
        service.get_session(room_id, profile_id=profile["id"]).state.get(
            "story_chain_enabled"
        )
        is True
    )
    updated = service.update_room_settings(
        room_id, profile["id"], {"story_chain_enabled": False}
    )
    assert updated["story_chain_enabled"] is False
    assert (
        service.get_session(room_id, profile_id=profile["id"]).state.get(
            "story_chain_enabled"
        )
        is False
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        anchor = str(state.get("current_node_id") or "")
        state["node_beats"] = {anchor: 1}
        service.repo.update_state(session, room, state)

    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        blocked_tool = service.tools.execute(
            ctx, "propose_story_chain", {"action": "关闭后不应触发", "reason": "测试"}
        )
    finally:
        db.__exit__(None, None, None)
    assert blocked_tool["ok"] is False
    assert "未开启新故事链路" in str(blocked_tool.get("error"))

    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "港口暗线",
                    "summary": "你们转向码头调查新的方向。",
                    "guidance": "沿新方向调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    try:
        service.start_fork_branch(room_id, "关闭后不应开启", profile_id=profile["id"])
        raise AssertionError("关闭后应拦截新走向")
    except GameError as exc:
        assert exc.code == "STORY_CHAIN_DISABLED"

    # 重新开启后允许开启新走向。
    reopened = service.update_room_settings(
        room_id, profile["id"], {"story_chain_enabled": True}
    )
    assert reopened["story_chain_enabled"] is True
    service.start_fork_branch(room_id, "重新开启新走向", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    assert any(
        item.get("chain_id") != ROOT_CHAIN_ID for item in list_chains(state)
    )

    # 预设故事默认关闭；房主可在设置中显式开启。
    coc_profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    preset_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=coc_profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    assert (
        service.room_settings(preset_room_id, coc_profile["id"])[
            "story_chain_enabled"
        ]
        is False
    )
    preset_updated = service.update_room_settings(
        preset_room_id, coc_profile["id"], {"story_chain_enabled": True}
    )
    assert preset_updated["story_chain_enabled"] is True
    service.update_room_settings(
        preset_room_id, coc_profile["id"], {"story_chain_enabled": False}
    )
    assert (
        service.room_settings(preset_room_id, coc_profile["id"])[
            "story_chain_enabled"
        ]
        is False
    )

    # 生成式房间在开局前关闭开关：开局不登记根链。
    disabled_room_id = _generated_room(profile)
    service.update_room_settings(
        disabled_room_id, profile["id"], {"story_chain_enabled": False}
    )
    service.start(disabled_room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, disabled_room_id)
        disabled_state = dict(room.state_json or {})
    assert root_chain(disabled_state) is None
    assert (
        service.get_session(disabled_room_id, profile_id=profile["id"]).state.get(
            "story_chain_enabled"
        )
        is False
    )


def test_story_chain_quality_metrics_feed_flywheel_report_and_ci_gate(
    client, monkeypatch
) -> None:
    from app.application import flywheel_service, story_chain_eval_platform
    from app.application.flywheel_service import (
        report_markdown,
        story_chain_quality_metrics,
    )
    from app.config import settings

    story_chain_eval_platform.persist_evaluation(
        room_id=4321,
        chain_id="chain__metrics_1",
        report={
            "schema_version": "story_chain_evaluation.v1",
            "stage": "completion",
            "mode": "ending",
            "play_mode": "roleplay",
            "role_visibility_policy": "visible",
            "passed": True,
            "score": 88.0,
            "hard_gate_failed": [],
            "issues": [],
            "llm": {"rubric": {"score": 88.0}},
        },
        mode="ending",
        play_mode="roleplay",
        role_visibility_policy="visible",
        source="runtime",
    )
    metrics = story_chain_quality_metrics()
    assert metrics["evaluations"] >= 1
    assert metrics["schema_version"] == "story_chain_eval_platform.v1"
    assert "by_mode" in metrics and "by_play_mode" in metrics
    assert "usage" in metrics
    assert "branch_agent" in metrics["usage"]
    assert "branch_eval" in metrics["usage"]
    markdown = report_markdown(
        {
            "scenarios": ["custom"],
            "provider": "deepseek",
            "model": "deepseek-flash",
            "leaks": 0,
            "summary": {
                "rooms": 1,
                "replay_samples": 1,
                "completion_rate": 1.0,
                "ending_rate": 1.0,
                "anchor_hit_rate": 1.0,
                "required_fact_recall_avg": 1.0,
                "contradictions": 0,
                "validation_blocked": 0,
                "guide_stuck_turns": 0,
                "replan_turns": 0,
                "tool_failures": 0,
                "unlinked_effects": 0,
                "replay_consistent": True,
                "story_depth_profile_complete_rate": 1.0,
                "story_event_graph_orphans": 0,
                "story_planning_consistency_ok": True,
                "story_review_ok": True,
                "story_review_error_count": 0,
                "story_review_warning_count": 0,
                "foreshadowing_total": 1,
                "foreshadowing_paid": 1,
                "foreshadowing_overdue": 0,
                "story_chain_quality": metrics,
            },
        }
    )
    assert "故事链路与分支评测（测试中台）" in markdown
    assert "按玩法分布" in markdown

    # 低于阈值时飞轮 CI 发布门禁阻断。
    import contextlib
    import io
    import json
    from scripts.flywheel_ci import main

    monkeypatch.setattr(
        flywheel_service,
        "story_chain_quality_metrics",
        lambda: {
            "evaluations": 10,
            "passed": 2,
            "failed": 8,
            "pass_rate": 0.2,
            "average_score": 40.0,
            "by_mode": {},
            "by_play_mode": {},
            "hard_gate_failure_counts": {"branch.secret_leak": 8},
            "llm_rubric_records": 0,
            "usage": {},
        },
    )
    monkeypatch.setattr(settings, "flywheel_story_chain_min_samples", 5)
    monkeypatch.setattr(settings, "flywheel_story_chain_min_pass_rate", 0.8)
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(
            [
                "--baseline",
                "data/golden/flywheel/agent_story.json",
                "--baseline",
                "data/golden/flywheel/agent_host.json",
            ]
        )
    assert code == 1
    report = json.loads(buffer.getvalue())
    assert "story_chain_quality" in report["failed_baselines"]
    assert report["story_chain_quality"]["pass_rate"] == 0.2


def test_failed_chain_evaluation_creates_candidate_experience_card(
    client, monkeypatch
) -> None:
    from app.application import story_chain_eval_platform
    from app.infrastructure.db.models import NarrativeExperience
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    report = {
        "schema_version": "story_chain_evaluation.v1",
        "stage": "generation",
        "mode": "failed",
        "play_mode": "roleplay",
        "role_visibility_policy": "visible",
        "passed": False,
        "score": None,
        "hard_gate_failed": ["story_chain.placeholder"],
        "issues": [{"code": "story_chain.placeholder", "detail": "占位模板"}],
        "llm": {},
    }
    for _ in range(2):
        story_chain_eval_platform.persist_evaluation(
            room_id=5555,
            chain_id="chain__exp_1",
            report=report,
            mode="failed",
            play_mode="roleplay",
            role_visibility_policy="visible",
            source="runtime_generation",
        )
    with db_session() as session:
        row = session.scalar(
            select(NarrativeExperience).where(
                NarrativeExperience.pattern_key == "chain_placeholder_template"
            )
        )
        assert row is not None
        assert row.status in {"candidate", "validated"}
        assert row.source == "story_chain_eval"
        assert int(row.occurrences or 0) >= 2


def test_live_other_evaluations_and_non_narrative_platform(client) -> None:
    from app.application.other_eval_platform import OtherEvaluationPlatform
    from app.infrastructure.db.models import (
        CharacterAgentTrace,
        LlmUsageRecord,
    )
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    profile = _profile()
    room_id = _generated_room(profile)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        repo = service.repo
        repo.append_event(
            session,
            room,
            "room.chat",
            "table",
            "table",
            "player",
            None,
            {"text": "现在到哪了？", "ooc": True, "target": "kp"},
        )
        repo.append_event(
            session,
            room,
            "room.chat",
            "table",
            "table",
            "ai",
            None,
            {
                "text": "你们在旧码头。",
                "ooc": True,
                "target": "kp",
                "from": "ai_kp",
                "source": "llm_kp_ooc",
                "state_unchanged": True,
                "latency_ms": 120,
                "usage": {"total_tokens": 30},
            },
        )
        repo.append_event(
            session,
            room,
            "a2a.responded",
            "system",
            "dm",
            "system",
            None,
            {
                "request_id": "r1",
                "from_agent": "system",
                "to_agent": "a2a",
                "task": "demo",
                "status": "ok",
                "latency_ms": 50,
                "usage": {"total_tokens": 10},
            },
        )
        session.add(
            CharacterAgentTrace(
                profile_id=profile["id"],
                room_id=room_id,
                provider="openai_compatible",
                model="fake-model",
                source="model",
                request_json={},
                raw_output_json={},
                sheet_json={},
                fallback_fields_json=[],
                field_sources_json={},
                server_skills_json=[],
                latency_ms=80,
                total_tokens=20,
                cost_usd=0.001,
                ready=True,
            )
        )
        session.add(
            LlmUsageRecord(
                provider="openai_compatible",
                purpose="item_agent",
                model="fake-model",
                total_tokens=15,
                cost_usd=0.0005,
                latency_ms=100,
            )
        )
        repo.append_event(
            session,
            room,
            "gm.assist",
            "dm",
            "dm",
            "ai",
            None,
            {"reply": "建议描述现场。", "from": "llm_kp_assist", "usage": {"total_tokens": 12}},
        )
        from app.infrastructure.db.models import InteractionEvent

        session.add(
            InteractionEvent(
                room_id=room_id,
                input_type="gm_assist",
                response_ms=90,
                llm_calls=1,
            )
        )
        session.add(
            InteractionEvent(
                room_id=room_id,
                input_type="gm_narration",
                assist_seq=1,
            )
        )
    summary = OtherEvaluationPlatform().summary()
    by_id = {item["id"]: item for item in summary["items"]}
    assert by_id["kp_ooc"]["source"].startswith("live:")
    assert by_id["kp_ooc"]["metrics"]["queries"] >= 1
    assert by_id["kp_ooc"]["metrics"]["replies"] >= 1
    assert by_id["kp_ooc"]["metrics"]["state_changes"] == 0
    assert by_id["a2a"]["source"].startswith("live:")
    assert by_id["a2a"]["metrics"]["responded"] >= 1
    assert by_id["character_agent"]["source"] == "live:character_agent_trace"
    assert by_id["character_agent"]["metrics"]["traces"] >= 1
    assert by_id["item_agent"]["metrics"].get("live_usage")
    assert by_id["kp_assist"]["source"].startswith("live:")
    assert by_id["kp_assist"]["metrics"]["queries"] >= 1
    assert by_id["kp_assist"]["metrics"]["adoption_rate"] > 0

    response = client.get("/api/v1/quality-platform/non-narrative-evaluations")
    assert response.status_code == 200
    payload = response.json()
    assert payload["schema_version"] == "non_narrative_eval_platform.v1"
    ids = {item["id"] for item in payload["items"]}
    assert {
        "rules_correctness",
        "multiplayer_collaboration",
        "ui_e2e",
        "performance",
    } <= ids
    by_nn = {item["id"]: item for item in payload["items"]}
    assert by_nn["rules_correctness"]["metrics"]["rulesets"] >= 1
    assert by_nn["multiplayer_collaboration"]["metrics"]["kp_ooc_replies"] >= 1
    assert by_nn["performance"]["metrics"]["llm_records"] >= 1
    summary_response = client.get("/api/v1/quality-platform/summary")
    assert summary_response.status_code == 200
    assert "non_narrative" in summary_response.json()


def test_experience_auto_validate_and_ab_experiment_api(client, monkeypatch) -> None:
    from app.application import story_chain_eval_platform
    from app.application.narrative_platform import NarrativeQualityPlatformService
    from app.infrastructure.db.models import NarrativeExperience
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    report = {
        "schema_version": "story_chain_evaluation.v1",
        "stage": "completion",
        "mode": "ending",
        "play_mode": "roleplay",
        "role_visibility_policy": "visible",
        "passed": False,
        "score": None,
        "hard_gate_failed": ["branch.archive_missing"],
        "issues": [{"code": "branch.archive_missing", "detail": "归档缺失"}],
        "llm": {},
    }
    for _ in range(3):
        story_chain_eval_platform.persist_evaluation(
            room_id=6666,
            chain_id="chain__auto_exp",
            report=report,
            mode="ending",
            play_mode="roleplay",
            role_visibility_policy="visible",
            source="runtime_generation",
        )
    with db_session() as session:
        row = session.scalar(
            select(NarrativeExperience).where(
                NarrativeExperience.pattern_key == "chain_archive_missing"
            )
        )
        assert row is not None
        assert row.status in {"validated", "active"}
    # API：批量自动验证高频候选经验卡。
    platform = NarrativeQualityPlatformService()
    created = platform.create_experience(
        dimension="narrative_craft",
        pattern="自动验证测试模式",
        principle="出现次数达到阈值应自动进入 validated",
        constraint_text="候选经验达到阈值后自动验证",
        check_hint="检查状态迁移历史",
        status="candidate",
        source="curated",
    )
    with db_session() as session:
        test_row = session.get(
            NarrativeExperience, int(created["experience_id"])
        )
        assert test_row is not None
        test_row.occurrences = 5
    promoted = client.post(
        "/api/v1/quality-platform/experiences/auto-promote",
        json={"min_occurrences": 5},
    )
    assert promoted.status_code == 200, promoted.text
    payload = promoted.json()
    assert payload["promoted_count"] >= 1
    assert any(
        int(item.get("experience_id") or 0) == int(created["experience_id"])
        for item in payload["promoted"]
    )
    with db_session() as session:
        refreshed = session.get(
            NarrativeExperience, int(created["experience_id"])
        )
        assert refreshed is not None and refreshed.status == "validated"

    # A/B 稳定分桶与两版本评测比较。
    first = client.get(
        "/api/v1/quality-platform/experiments/assignment",
        params={"experiment_id": "exp_prompt_v1", "room_id": 42},
    ).json()
    second = client.get(
        "/api/v1/quality-platform/experiments/assignment",
        params={"experiment_id": "exp_prompt_v1", "room_id": 42},
    ).json()
    assert first["variant"] in {"A", "B"}
    assert first["variant"] == second["variant"]
    eval_a = platform.evaluate_markdown(
        "## 标题\n\nThe lighthouse mystery\n\n## 梗概\n\n雾港故事。",
        title="A",
        use_llm=False,
    )
    eval_b = platform.evaluate_markdown(
        "## 标题\n\nThe lighthouse mystery\n\n## 梗概\n\n另一个雾港故事。",
        title="B",
        use_llm=False,
    )
    from app.config import settings

    monkeypatch.setattr(settings, "quality_ab_min_samples_per_variant", 2)
    insufficient = client.post(
        "/api/v1/quality-platform/experiments/ab-compare",
        json={
            "experiment_id": "exp_prompt_v1",
            "variant_a_evaluation_ids": [eval_a["evaluation_id"]],
            "variant_b_evaluation_ids": [eval_b["evaluation_id"]],
        },
    )
    assert insufficient.status_code == 200, insufficient.text
    assert insufficient.json()["winner"] == "insufficient_data"
    assert insufficient.json()["sample_sufficient"] is False
    monkeypatch.setattr(settings, "quality_ab_min_samples_per_variant", 1)
    compared = client.post(
        "/api/v1/quality-platform/experiments/ab-compare",
        json={
            "experiment_id": "exp_prompt_v1",
            "variant_a_evaluation_ids": [eval_a["evaluation_id"]],
            "variant_b_evaluation_ids": [eval_b["evaluation_id"]],
        },
    )
    assert compared.status_code == 200, compared.text
    ab = compared.json()
    assert ab["schema_version"] == "quality_ab_experiment.v1"
    assert ab["winner"] in {"A", "B", "tie"}
    assert ab["variant_a"]["samples"] == 1
    assert ab["variant_b"]["samples"] == 1
    assert ab["sample_sufficient"] is True


def test_ui_e2e_runner_and_quality_tuning_apply(client, tmp_path) -> None:
    import json
    from pathlib import Path as _Path
    from types import SimpleNamespace
    from app.application.ui_e2e_service import run_ui_e2e
    from app.application.narrative_data_platform import NarrativeDataPlatform
    from app.infrastructure.db.models import (
        NarrativeExperienceAttribution,
        utcnow,
    )
    from app.infrastructure.db.session import db_session

    def fake_runner(cmd, **kwargs):
        out_dir = _Path(cmd[cmd.index("--out") + 1])
        report = {
            "provider": "mock",
            "scenario": "custom",
            "runs": [
                {
                    "mode": "ai_gm",
                    "completed": True,
                    "error": "",
                    "checks": {"auth_ok": True, "no_leak": True},
                }
            ],
        }
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "modes_fake.json").write_text(
            json.dumps(report, ensure_ascii=False), encoding="utf-8"
        )
        return SimpleNamespace(returncode=0, stderr="")

    ran = run_ui_e2e(mock=True, out_dir=tmp_path, runner=fake_runner)
    assert ran["ran"] is True
    assert ran["passed"] is True
    assert ran["report"]["runs"] == 1
    assert ran["report"]["checks"]["ai_gm#1"] is True

    # 自动调优：正归因 validated → active；负归因 active → retired。
    data = NarrativeDataPlatform()
    positive = data.create_experience(
        dimension="narrative_craft",
        pattern="正归因经验",
        principle="正贡献经验应自动激活",
        constraint_text="正贡献约束",
        check_hint="检查贡献分",
        status="validated",
        source="curated",
    )
    negative = data.create_experience(
        dimension="narrative_craft",
        pattern="负归因经验",
        principle="负贡献经验应自动退役",
        constraint_text="负贡献约束",
        check_hint="检查贡献分",
        status="active",
        source="curated",
    )
    now = utcnow()
    with db_session() as session:
        for offset in range(2):
            session.add(
                NarrativeExperienceAttribution(
                    suite_id=9100,
                    reference_run_id=1,
                    experience_id=int(positive["experience_id"]),
                    dimension="narrative_craft",
                    status="completed",
                    contribution_score=1.25,
                    score_delta=1.25,
                    decision="promote",
                    report_json={},
                    created_at=now,
                )
            )
            session.add(
                NarrativeExperienceAttribution(
                    suite_id=9100,
                    reference_run_id=1,
                    experience_id=int(negative["experience_id"]),
                    dimension="narrative_craft",
                    status="completed",
                    contribution_score=-1.4,
                    score_delta=-1.4,
                    decision="prune",
                    report_json={},
                    created_at=now,
                )
            )
    analyzed = client.post("/api/v1/quality-platform/tuning/analyze")
    assert analyzed.status_code == 200, analyzed.text
    report = analyzed.json()
    assert report["schema_version"] == "quality_tuning.v1"
    assert isinstance(report["proposals"], list)
    assert any(
        item["target"] == f"experience:{positive['experience_id']}"
        for item in report["proposals"]
    )
    applied = client.post("/api/v1/quality-platform/tuning/apply")
    assert applied.status_code == 200, applied.text
    payload = applied.json()
    assert any(
        int(item.get("experience_id") or 0) == int(positive["experience_id"])
        for item in payload["activated"]
    )
    assert any(
        int(item.get("experience_id") or 0) == int(negative["experience_id"])
        for item in payload["retired"]
    )
    # 清理，避免 active 经验污染后续评测。
    for exp_id in (positive["experience_id"], negative["experience_id"]):
        data.update_experience_status(int(exp_id), "retired", "test cleanup")


def test_browser_smoke_runner_quality_cycle_and_ci(tmp_path, monkeypatch) -> None:
    import json
    from pathlib import Path as _Path
    from types import SimpleNamespace
    from app.application.ui_e2e_service import run_browser_smoke
    from app.application.non_narrative_eval_platform import (
        NonNarrativeEvaluationPlatform,
    )
    from scripts.quality_cycle import main as cycle_main

    out_path = tmp_path / "ui_browser_smoke.json"

    def fake_runner(cmd, **kwargs):
        target = _Path(cmd[-1])
        report = {
            "passed": True,
            "steps": {
                "home": {"passed": True},
                "quality_platform": {"passed": True},
                "mobile_layout": {"passed": True},
                "interactive_smoke": {"passed": True},
            },
            "page_errors": [],
        }
        target.write_text(json.dumps(report), encoding="utf-8")
        return SimpleNamespace(returncode=0, stderr="")

    ran = run_browser_smoke(
        base_url="http://127.0.0.1:8900", out_path=out_path, runner=fake_runner
    )
    assert ran["ran"] is True
    assert ran["passed"] is True
    assert ran["report"]["steps"]["quality_platform"]["passed"] is True

    # 非叙事平台可读取浏览器冒烟产物
    eval_dir = tmp_path / "eval"
    eval_dir.mkdir()
    (eval_dir / "ui_browser_smoke_20261229.json").write_text(
        json.dumps({"passed": True}), encoding="utf-8"
    )
    ui_item = NonNarrativeEvaluationPlatform(eval_dir=eval_dir)._ui_e2e()
    assert ui_item["status"] == "pass"
    assert "ui_browser_smoke" in ui_item["source"]

    # 周期任务脚本输出报告
    cycle_out = tmp_path / "cycle.json"
    code = cycle_main(["--out", str(cycle_out)])
    assert code == 0
    payload = json.loads(cycle_out.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "quality_cycle.v1"
    assert "tuning" in payload
    assert "non_narrative" in payload
    assert "proposals" in payload["tuning"]

    workflow = _Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "scripts/quality_cycle.py" in workflow
    assert "--run-e2e-mock" in workflow


def test_runtime_ab_experiment_assignment_and_constraint(monkeypatch) -> None:
    from app.application import quality_experiment_service
    from app.application.dynamic_branch_service import build_branch_messages
    from app.config import settings

    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)
    monkeypatch.setattr(settings, "quality_ab_experiment_id", "exp_runtime_ab")
    profile = _profile()
    room_id = _generated_room(profile)
    monkeypatch.setattr(
        quality_experiment_service,
        "assign_variant",
        lambda experiment_id, room_id, variants=("A", "B"): {
            "schema_version": "quality_ab_experiment.v1",
            "experiment_id": experiment_id,
            "room_id": int(room_id),
            "variant": "B",
            "variants": ["A", "B"],
            "strategy": "stable_hash",
        },
    )
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    experiment = state.get("quality_experiment") or {}
    assert experiment.get("experiment_id") == "exp_runtime_ab"
    assert experiment.get("variant") == "B"
    assert experiment.get("constraint")
    view = service.get_session(room_id, profile_id=profile["id"])
    view_experiment = view.state.get("quality_experiment") or {}
    assert view_experiment.get("variant") == "B"
    assert "constraint" not in view_experiment
    assert any(
        event["type"] == "quality.experiment.assigned"
        for event in service.get_events(room_id)
    )
    snapshot = build_branch_context_snapshot(
        run_sheet={"title": "灯塔", "premise": "雾港悬疑。"},
        state=state,
        current_node={"id": "kn_01", "title": "旧码头", "summary": "潮声"},
        player_action="转向码头",
        anchor_node_id="kn_01",
        return_to="",
        branch_mode="fork",
    )
    assert snapshot["quality_experiment"]["variant"] == "B"
    messages = build_branch_messages(snapshot)
    assert "实验变体约束" in messages[0]["content"]
    assert experiment["constraint"] in messages[0]["content"]


def test_ending_prevalidation_blocks_and_records_quality_failure(
    monkeypatch,
) -> None:
    from app.config import settings
    from app.domain.dynamic_branch import active_branch
    from app.domain.errors import GameError
    from app.application import story_chain_eval_platform
    import app.tools.registry as registry_module

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)
    profile = _profile()
    room_id = _generated_room(profile)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "港口暗线",
                    "summary": "你们转向码头调查新的方向。",
                    "guidance": "沿新方向调查。",
                }
            ],
            "new_clues": [],
            "ending": (
                {
                    "title": "雾港新局",
                    "summary": "新走向在码头收束。",
                    "epilogue": "晨雾散去。",
                }
                if kwargs.get("branch_mode") == "ending"
                else None
            ),
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    service.start_fork_branch(room_id, "改查码头走私线", profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    chain_id = str(active_branch(state).get("chain_id"))

    monkeypatch.setattr(
        registry_module,
        "build_chain_quality_report",
        lambda **kwargs: {
            "schema_version": "story_chain_evaluation.v1",
            "stage": "pre_ending",
            "passed": False,
            "hard_gate_failed": ["branch.archive_missing"],
            "issues": [{"code": "branch.archive_missing"}],
            "llm": {},
        },
    )
    try:
        service.end_fork_branch(room_id, "收束", profile_id=profile["id"])
        raise AssertionError("应阻断不合格结局")
    except GameError as exc:
        assert exc.code == "BRANCH_ENDING_FAILED"
        assert "archive_missing" in exc.message
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    assert room.status == "playing"
    assert not state.get("ending_id")
    assert active_branch(state) is not None
    events = service.get_events(room_id)
    assert any(
        event["type"] == "story.chain.quality_failed"
        and event["payload"].get("stage") == "pre_ending"
        for event in events
    )
    prechecks = story_chain_eval_platform.list_evaluations(
        room_id=room_id, chain_id=chain_id
    )
    assert any(
        item["source"] == "runtime_precheck"
        and item["passed"] is False
        and "branch.archive_missing" in item["hard_gate_failed"]
        for item in prechecks
    )


def test_async_chain_cancel_supersede_and_timeout(monkeypatch) -> None:
    from app.config import settings
    from app.application.agent_job_service import AgentJobWorker
    from app.application.ui_e2e_service import run_ui_e2e  # noqa: F401
    from app.infrastructure.db.models import AgentJob
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    monkeypatch.setattr(settings, "llm_provider", "openai_compatible")
    monkeypatch.setattr(settings, "deepseek_api_key", "test-key")
    monkeypatch.setattr(settings, "story_dynamic_branch_enabled", True)
    monkeypatch.setattr(settings, "title_agent_llm_enabled", False)
    profile = _profile()
    room_id = _generated_room(profile)
    service = GameService(llm=_QuietLLM())
    service.start(room_id, profile_id=profile["id"])
    monkeypatch.setattr(
        DynamicBranchService,
        "plan_branch",
        lambda self, **kwargs: {
            "nodes": [
                {
                    "title": "码头暗线",
                    "summary": "你们转向码头调查新的方向。",
                    "guidance": "沿新方向调查。",
                }
            ],
            "new_clues": [],
            "source": "branch_agent",
            "model": "fake-branch",
            "usage": {},
        },
    )
    ctx, room, db = _ctx(service, room_id, profile["id"])
    try:
        first = service.tools.execute(
            ctx, "propose_story_chain", {"action": "第一条新链", "reason": "测试"}
        )
        second = service.tools.execute(
            ctx, "propose_story_chain", {"action": "第二条新链", "reason": "替换"}
        )
    finally:
        db.__exit__(None, None, None)
    assert first["ok"] is True and second["ok"] is True
    first_id = first["result"]["chain_id"]
    second_id = second["result"]["chain_id"]
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        jobs = list(
            session.scalars(
                select(AgentJob).where(
                    AgentJob.room_id == room_id,
                    AgentJob.kind == "story_chain_generate",
                )
            ).all()
        )
    first_chain = get_chain(state, first_id)
    assert first_chain is not None and first_chain["status"] == "cancelled"
    second_chain = get_chain(state, second_id)
    assert second_chain is not None
    assert second_chain["status"] == CHAIN_STATUS_GENERATING
    assert second_chain["budget"].get("reserved_tokens", 0) > 0
    by_chain = {
        str((job.payload_json or {}).get("chain_id")): job.status for job in jobs
    }
    assert by_chain[first_id] == "cancelled"
    assert by_chain[second_id] == "pending"
    # 已取消链的任务被跳过
    from app.application.story_chain_job_service import process_story_chain_job

    skipped = process_story_chain_job(
        {
            "room_id": room_id,
            "chain_id": first_id,
            "action": "第一条新链",
            "profile_id": profile["id"],
            "turn_id": "t-cancel",
        }
    )
    assert skipped["skipped"] is True
    # 玩家主动取消待生成链
    service.cancel_pending_story_chain(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    assert get_chain(state, second_id)["status"] == "cancelled"
    assert any(
        event["type"] == "story.chain.cancelled"
        and event["payload"].get("reason") == "cancelled_by_player"
        for event in service.get_events(room_id)
    )

    # 超时任务显式失败，不调用真实模型
    ctx2, room2, db2 = _ctx(service, room_id, profile["id"])
    try:
        third = service.tools.execute(
            ctx2, "propose_story_chain", {"action": "第三条新链", "reason": "超时"}
        )
    finally:
        db2.__exit__(None, None, None)
    third_id = third["result"]["chain_id"]
    monkeypatch.setattr(settings, "story_chain_job_timeout_seconds", 10)
    # 把链创建时间改成很久之前
    with db_session() as session:
        room = session.get(Room, room_id)
        state = copy.deepcopy(room.state_json or {})
        chain = get_chain(state, third_id)
        chain["created_at"] = "2020-01-01T00:00:00+00:00"
        service.repo.update_state(session, room, state)
    result = process_story_chain_job(
        {
            "room_id": room_id,
            "chain_id": third_id,
            "action": "第三条新链",
            "profile_id": profile["id"],
            "turn_id": "t-timeout",
        }
    )
    assert result.get("failed") is True and result.get("error") == "timeout"
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    assert get_chain(state, third_id)["status"] == CHAIN_STATUS_FAILED


def test_rubric_failure_closed_and_baseline_freshness_checks(tmp_path) -> None:
    import json
    from app.application.branch_eval_platform import evaluate_branch_bundle
    from app.application.narrative_eval_platform import evaluate_parsed_story
    from app.domain.narrative_quality_platform import parse_story_markdown
    from scripts.flywheel_ci import evaluate_baseline

    parsed = parse_story_markdown(
        "## 标题\n\n雾港钟楼\n\n## 梗概\n\n一段故事。"
    )

    def broken(_payload):
        raise RuntimeError("rubric unavailable")

    narrative = evaluate_parsed_story(
        parsed, llm_call=broken, use_llm=True
    )
    assert narrative["llm"]["status"] == "failed"
    assert narrative["llm"]["required"] is True
    assert narrative["llm"]["failed_closed"] is True
    assert narrative["overall"]["passed"] is False
    assert narrative["overall"]["pass_threshold"] == 60.0

    branch = evaluate_branch_bundle(
        {
            "branch_id": "b1",
            "branch_mode": "return",
            "nodes": [
                {
                    "id": "d1",
                    "title": "临时场景",
                    "summary": "玩家离开主线查看屋顶。",
                    "guidance": "回到主线。",
                    "required_facts": [],
                    "key_items": [],
                    "links": [{"to": "kn_02", "kind": "clue"}],
                }
            ],
            "return_to": "kn_02",
            "events": [
                {"type": "story.branch.entered"},
                {"type": "story.node.generated"},
                {"type": "story.branch.exited"},
            ],
            "branch_record": {
                "branch_id": "b1",
                "mode": "return",
                "depth": 1,
                "turns": 1,
                "max_nodes": 3,
                "max_turns": 5,
                "tokens_used": 10,
                "token_budget": 1000,
                "summary": "返回主线",
            },
        },
        llm_call=broken,
        use_llm=True,
    )
    assert branch["llm"]["status"] == "failed"
    assert branch["llm"]["required"] is True
    assert branch["llm"]["failed_closed"] is True
    assert branch["passed"] is False
    assert branch["pass_average"] == 3.5
    assert branch["pass_score"] == 70.0

    old_baseline = tmp_path / "old_baseline.json"
    old_baseline.write_text(
        json.dumps(
            {
                "agent_type": "story_agent",
                "samples": 1,
                "generated_at": "2020-01-01T00:00:00+00:00",
                "hard_pass": {"passed": True},
                "experiment": {"code_version": "v1"},
            }
        ),
        encoding="utf-8",
    )
    checked = evaluate_baseline(old_baseline)
    assert checked["status"] == "fail"
    assert any("基线已过期" in item for item in checked["issues"])
    assert any("样本数" in item for item in checked["warnings"])
    assert checked["baseline_age_days"] > 60
