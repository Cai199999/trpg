#!/usr/bin/env python3
"""故事链路层真实模型验收：deepseek-flash。

覆盖：
- 基线故事登记为根链（含玩法模式与角色信息可见性策略、质量报告）；
- 调查模式角色钩子对故事生成/根链与后续链路全程不可见；
- 主持触发事件（propose_story_chain）→ 异步入队 → Worker 真实生成新故事链路；
- 新链直接链级生成（不分段）+ 服务端质量审查/受控事实；
- 新链迭代嵌套与回滚恢复父链；
- 收束为新结局并写入链级质量报告与用量账本。

产物：data/golden/eval/story_chain_acceptance_20261229.json
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()
os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")

OUTPUT = (
    ROOT / "data" / "golden" / "eval" / "story_chain_acceptance_20261229.json"
)


def _new_generated_room(profile, adventure: str, *, play_mode: str, character: dict):
    from app.application.room_service import RoomCreateSpec, RoomService

    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            play_mode=play_mode,
            tags=["ocean", "investigation", "dark"],
            adventure=adventure,
            character=character,
        )
    )
    return room_id


def _inline_character(name: str, hook: str) -> dict:
    import copy as _copy

    from app.infrastructure.content.loader import ContentPackLoader

    sheet = _copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    sheet["name"] = name
    sheet["important_person"] = hook
    sheet["precious_item"] = f"{hook}的信物"
    sheet["secret_line"] = f"{hook}背后的隐藏秘密"
    return {"source": "inline", "sheet": sheet}


def _state_sheet(room_id: int) -> tuple[dict, dict]:
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        return (
            copy.deepcopy(room.state_json or {}),
            copy.deepcopy(room.run_sheet_json or {}),
        )


def _tool_ctx(service, room_id: int, profile_id: int):
    from app.infrastructure.db.session import db_session

    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def main() -> None:
    from app.application.agent_job_service import AgentJobWorker
    from app.application.game_service import GameService
    from app.application.llm_usage_service import summarize_llm_usage
    from app.application.profile_service import ProfileService
    from app.config import settings
    from app.domain.dynamic_branch import active_branch
    from app.domain.story_chain import (
        CHAIN_STATUS_ACTIVE,
        CHAIN_STATUS_ROLLED_BACK,
        ROOT_CHAIN_ID,
        get_chain,
        list_chains,
        root_chain,
    )
    from app.infrastructure.db.models import AgentJob
    from app.infrastructure.db.session import db_session, init_db
    from sqlalchemy import select

    init_db()
    reset_mysql_schema()
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        raise SystemExit(
            "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收"
        )
    model = (
        settings.branch_agent_model
        or settings.story_pipeline_model
        or settings.story_draft_model
        or settings.deepseek_model
    )
    profile = next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )
    service = GameService()

    # ---- 调查模式：角色钩子全程不可见 + 基线根链 ----
    inv_hook = "灯塔往事绝密钩子"
    inv_room = _new_generated_room(
        profile,
        "雾港灯塔守塔人失踪，调查者查清真相。",
        play_mode="investigation",
        character=_inline_character("调查员甲", inv_hook),
    )
    service.start(inv_room, profile_id=profile["id"])
    inv_state, inv_sheet = _state_sheet(inv_room)
    inv_root = root_chain(inv_state)
    inv_premise = str(inv_sheet.get("premise") or "")
    inv_leak = inv_hook in json.dumps(inv_sheet, ensure_ascii=False) or inv_hook in inv_premise
    investigation_report = {
        "room_id": inv_room,
        "baseline_chain": {
            "chain_id": (inv_root or {}).get("chain_id"),
            "mode": (inv_root or {}).get("mode"),
            "play_mode": (inv_root or {}).get("play_mode"),
            "role_visibility_policy": (inv_root or {}).get("role_visibility_policy"),
        },
        "character_hook_in_sheet_or_premise": inv_leak,
    }

    # ---- 饰演模式：基线根链 -> 主持触发异步新链 -> 嵌套/回滚 -> 收束 ----
    room_id = _new_generated_room(
        profile,
        "潮水涨满前的旧码头连续有人失踪；调查者可沿码头走私灯油的暗线转向另一条真相。",
        play_mode="roleplay",
        character=_inline_character("记者乙", "失踪的哥哥"),
    )
    service.start(room_id, profile_id=profile["id"])
    base_state, base_sheet = _state_sheet(room_id)
    root = root_chain(base_state)
    base_case_facts = copy.deepcopy(base_sheet.get("case_facts") or {})
    base_clue_count = len(base_sheet.get("clues") or [])
    root_report = {
        "chain_id": (root or {}).get("chain_id"),
        "mode": (root or {}).get("mode"),
        "play_mode": (root or {}).get("play_mode"),
        "role_visibility_policy": (root or {}).get("role_visibility_policy"),
        "quality_passed": (
            (root or {}).get("quality_report") or {}
        ).get("passed"),
    }

    # 主持 Agent 判定触发故事链路事件（工具直接触发异步任务）。
    action_text = "不再追查灯塔旧线，转去码头追查走私灯油的新方向。"
    ctx, room, db = _tool_ctx(service, room_id, profile["id"])
    try:
        result = service.tools.execute(
            ctx,
            "propose_story_chain",
            {
                "action": action_text,
                "reason": "玩家明确放弃当前主线目标并转向码头走私线",
                "evidence": "玩家说不再追查灯塔，改查码头灯油账目",
            },
        )
    finally:
        db.__exit__(None, None, None)
    queued = result.get("result") if isinstance(result, dict) else {}
    triggered_ok = bool(result.get("ok")) and bool((queued or {}).get("queued"))
    chain_id = str((queued or {}).get("chain_id") or "")
    pending_state, _ = _state_sheet(room_id)
    pending_chain = get_chain(pending_state, chain_id)
    with db_session() as session:
        job = session.scalar(
            select(AgentJob).where(
                AgentJob.room_id == room_id,
                AgentJob.kind == "story_chain_generate",
            )
        )
    pending_report = {
        "triggered_ok": triggered_ok,
        "chain_id": chain_id,
        "pending_status": (pending_chain or {}).get("status"),
        "job_id": getattr(job, "id", None),
        "triggered_event": any(
            event["type"] == "story.chain.triggered"
            for event in service.get_events(room_id)
        ),
    }

    # 后台 Worker 异步生成真实新链（不阻塞之前返回）。
    worker = AgentJobWorker()
    worker_processed = worker.run_once()
    after_state, _ = _state_sheet(room_id)
    active_chain = get_chain(after_state, chain_id)
    ready_event = any(
        event["type"] == "story.chain.ready"
        for event in service.get_events(room_id)
    )
    first_branch = active_branch(after_state)
    first_node_id = str(after_state.get("current_node_id") or "")
    generation_report = {
        "worker_processed": worker_processed,
        "status": (active_chain or {}).get("status"),
        "title": (active_chain or {}).get("title"),
        "summary": (active_chain or {}).get("summary"),
        "nodes": list((active_chain or {}).get("node_ids") or []),
        "node_titles": list((active_chain or {}).get("node_titles") or []),
        "facts": len((active_chain or {}).get("facts") or []),
        "parent_chain_id": (active_chain or {}).get("parent_chain_id"),
        "depth": (active_chain or {}).get("depth"),
        "play_mode": (active_chain or {}).get("play_mode"),
        "role_visibility_policy": (active_chain or {}).get("role_visibility_policy"),
        "ready_event": ready_event,
        "quality_generation_passed": (
            (active_chain or {}).get("quality_report") or {}
        ).get("passed"),
    }

    # 真实行动推进新链（触发续写/GM 叙事）。
    turns: list[dict] = []
    for index in range(2):
        state_now, sheet_now = _state_sheet(room_id)
        current_id = str(state_now.get("current_node_id") or "")
        from app.domain.session_overlay import effective_run_sheet

        effective = effective_run_sheet(sheet_now, state_now)
        node = next(
            (
                item
                for item in (effective.get("key_nodes") or [])
                if isinstance(item, dict) and item.get("id") == current_id
            ),
            {},
        )
        action = (
            f"我继续调查「{node.get('title') or '当前场景'}」，"
            f"查看这里的线索并推进这一走向。"
        )
        service.act(room_id, action, profile_id=profile["id"])
        state_after, _ = _state_sheet(room_id)
        events = service.get_events(room_id)
        narrations = [
            str((event.get("payload") or {}).get("text") or "")
            for event in events
            if event["type"] == "narrative.completed"
        ]
        chain_now = get_chain(state_after, chain_id)
        turns.append(
            {
                "action": action[:200],
                "current_node_id": state_after.get("current_node_id"),
                "chain_nodes": list((chain_now or {}).get("node_ids") or []),
                "chain_status": (chain_now or {}).get("status"),
                "narrative_tail": narrations[-1][-300:] if narrations else "",
            }
        )

    # 嵌套新链（在同一新走向节点上再分出一条链）后回滚，验证父链恢复。
    state_before_nest, _ = _state_sheet(room_id)
    active_before_nest = active_branch(state_before_nest)
    nested_started = False
    nested_error = ""
    try:
        service.start_fork_branch(
            room_id,
            "在码头走私线里再分出一条追查旧灯塔暗道的支线。",
            profile_id=profile["id"],
        )
        nested_started = True
    except Exception as exc:  # noqa: BLE001
        nested_error = str(exc)[:300]
    state_nested, _ = _state_sheet(room_id)
    chains_after_nest = list_chains(state_nested)
    nested_chain = next(
        (
            item
            for item in chains_after_nest
            if str(item.get("parent_chain_id") or "") == chain_id
        ),
        None,
    )
    rollback_ok = False
    rollback_error = ""
    if nested_started:
        try:
            service.rollback_fork_branch(room_id, profile_id=profile["id"])
            rollback_ok = True
        except Exception as exc:  # noqa: BLE001
            rollback_error = str(exc)[:300]
    state_after_rollback, _ = _state_sheet(room_id)
    parent_chain_restored = get_chain(state_after_rollback, chain_id)
    rollback_report = {
        "nested_started": nested_started,
        "nested_error": nested_error,
        "nested_chain_id": (nested_chain or {}).get("chain_id"),
        "nested_depth": (nested_chain or {}).get("depth"),
        "nested_parent_chain_id": (nested_chain or {}).get("parent_chain_id"),
        "nested_status_after_rollback": (
            get_chain(state_after_rollback, str((nested_chain or {}).get("chain_id") or ""))
            or {}
        ).get("status"),
        "rollback_ok": rollback_ok,
        "rollback_error": rollback_error,
        "parent_chain_status": (parent_chain_restored or {}).get("status"),
        "active_branch_chain_id": (
            (active_branch(state_after_rollback) or {}).get("chain_id")
        ),
        "expected_parent_chain_id": chain_id,
        "active_before_nest": (active_before_nest or {}).get("chain_id"),
    }

    # 收束新链为新结局并生成链级质量报告。
    end_error = ""
    state_before_end, _ = _state_sheet(room_id)
    if active_branch(state_before_end) is not None:
        try:
            service.end_fork_branch(
                room_id,
                "我决定收束这条新走向，面对它带来的结果。",
                profile_id=profile["id"],
            )
        except Exception as exc:  # noqa: BLE001
            end_error = str(exc)[:300]
    final_state, final_sheet = _state_sheet(room_id)
    ended_chain = get_chain(final_state, chain_id)
    quality = (ended_chain or {}).get("quality_report") or {}
    usage = summarize_llm_usage(room_id=room_id, limit=500)
    branch_usage = {
        purpose: info
        for purpose, info in (usage.get("by_purpose") or {}).items()
        if str(purpose).startswith("branch_agent")
    }
    events = [event["type"] for event in service.get_events(room_id)]
    completion_report = {
        "end_error": end_error,
        "status": (ended_chain or {}).get("status"),
        "ending_id": (ended_chain or {}).get("ending_id"),
        "ending_title": final_state.get("ending_title"),
        "ending_summary": final_state.get("ending"),
        "quality_passed": quality.get("passed"),
        "quality_failed_codes": quality.get("hard_gate_failed") or [],
        "quality_rubric_version": quality.get("rubric_version"),
        "chain_nodes": list((ended_chain or {}).get("node_ids") or []),
        "archived_count": len((ended_chain or {}).get("archived_path") or []),
        "events": {
            key: key in events
            for key in (
                "story.chain.triggered",
                "story.chain.ready",
                "story.chain.created",
                "story.chain.completed",
                "story.chain.quality_failed",
                "story.branch.entered",
                "story.branch.exited",
            )
        },
        "usage_by_purpose": branch_usage,
    }

    checks = {
        "model_real": settings.llm_provider != "mock"
        and bool(settings.deepseek_api_key),
        "investigation_baseline_chain_registered": (
            investigation_report["baseline_chain"]["chain_id"] == ROOT_CHAIN_ID
            and investigation_report["baseline_chain"]["play_mode"]
            == "investigation"
            and investigation_report["baseline_chain"]["role_visibility_policy"]
            == "hidden"
        ),
        "investigation_hides_character_hook": not inv_leak,
        "roleplay_baseline_chain_registered": (
            root_report["chain_id"] == ROOT_CHAIN_ID
            and root_report["mode"] == "baseline"
            and root_report["play_mode"] == "roleplay"
            and root_report["role_visibility_policy"] == "visible"
        ),
        "host_trigger_queued_async": triggered_ok
        and pending_report["pending_status"] == "generating"
        and pending_report["triggered_event"],
        "worker_generated_new_chain": (
            generation_report["status"] == CHAIN_STATUS_ACTIVE
            and bool(generation_report["nodes"])
            and generation_report["parent_chain_id"] == ROOT_CHAIN_ID
            and generation_report["depth"] == 1
            and generation_report["play_mode"] == "roleplay"
            and generation_report["role_visibility_policy"] == "visible"
            and generation_report["ready_event"]
            and generation_report["quality_generation_passed"] is True
        ),
        "new_chain_progressed_turns": all(
            bool(item["narrative_tail"]) for item in turns
        )
        and len(turns) == 2,
        "nested_chain_created_and_rolled_back": nested_started
        and rollback_ok
        and rollback_report["nested_depth"] == 2
        and rollback_report["nested_parent_chain_id"] == chain_id
        and rollback_report["nested_status_after_rollback"]
        == CHAIN_STATUS_ROLLED_BACK
        and rollback_report["parent_chain_status"] == CHAIN_STATUS_ACTIVE
        and rollback_report["active_branch_chain_id"] == chain_id,
        "new_chain_ended_with_generated_ending": (
            completion_report["status"] == "ended"
            and str(completion_report["ending_id"] or "").startswith(
                "ending_branch__"
            )
            and bool(completion_report["ending_title"])
        ),
        "chain_quality_review_passed": completion_report["quality_passed"]
        is True,
        "case_facts_and_base_clues_unchanged": (
            (final_sheet.get("case_facts") or {}) == base_case_facts
            and len(final_sheet.get("clues") or []) == base_clue_count
        ),
        "usage_recorded": bool(branch_usage),
    }
    result = {
        "schema_version": "story_chain_acceptance.v1",
        "generated_at": __import__("datetime").datetime.now(
            __import__("datetime").timezone.utc
        ).isoformat(timespec="seconds"),
        "model": model,
        "llm_provider": settings.llm_provider,
        "passed": all(checks.values()),
        "checks": checks,
        "investigation": investigation_report,
        "baseline": root_report,
        "async_trigger": pending_report,
        "new_chain_generation": generation_report,
        "turns": turns,
        "nesting_and_rollback": rollback_report,
        "completion": completion_report,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(
        json.dumps(
            {
                "passed": result["passed"],
                "checks": checks,
                "new_chain_title": generation_report["title"],
                "ending_title": completion_report["ending_title"],
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    if not result["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
