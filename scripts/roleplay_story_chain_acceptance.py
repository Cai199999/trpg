#!/usr/bin/env python3
"""14.10 饰演模式新链策略与临时分支边界真实模型验收（deepseek-flash）。

覆盖：
- 饰演模式生成式房间（含角色钩子与 secret_line）：
  持久新链/fork/新结局被策略拦截；临时发散 return 可进入并返回原主线；
  返回后正史状态/钩子 flags/秘密/结局条件恢复，分支只保留受控摘要；
  真实模型继续推进到既有结局（非分支生成结局）。
- 调查模式生成式房间：主持触发异步新链生成并由 Worker 完成（真实分支 Agent），
  链级质量审查通过并激活。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")
os.environ.setdefault("STORY_MEMORY_LLM_ENABLED", "false")
os.environ.setdefault("STORY_CHAIN_QUALITY_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = (
    ROOT
    / "data"
    / "golden"
    / "eval"
    / "roleplay_story_chain_acceptance_20261230.json"
)
SECRET_LINE = "验收专属角色暗线：绝不能被临时分支或新链改写"
HOOK_PERSON = "失踪的哥哥"


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _character_spec() -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    sheet["name"] = "验收记者"
    sheet["important_person"] = HOOK_PERSON
    sheet["meaningful_place"] = "潮汐灯塔"
    sheet["precious_item"] = "哥哥留下的怀表"
    sheet["secret_line"] = SECRET_LINE
    sheet["background"] = f"在寻找{HOOK_PERSON}的过程中卷入了灯塔事件。"
    return {"source": "inline", "sheet": sheet}


def _new_generated_room(profile: dict, *, play_mode: str) -> int:
    from app.application.room_service import RoomCreateSpec, RoomService

    return RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            play_mode=play_mode,
            tags=["ocean", "investigation", "dark"],
            adventure="潮水涨满前的旧码头连续有人失踪，调查者要在潮封前查清真相。",
            character=_character_spec(),
            time_target_min=30,
        )
    )


def _ctx(service, room_id: int, profile_id: int):
    from app.infrastructure.db.session import db_session

    db = db_session()
    session = db.__enter__()
    room = service.repo.get_room(session, room_id)
    member = service.repo.get_member_by_profile(session, room_id, profile_id)
    ruleset, pack = service._resolve_room_ruleset(session, room)
    ctx = service._tool_context(session, room, member, ruleset, pack)
    return ctx, room, db


def main() -> int:
    from sqlalchemy import select

    from scripts.story_tier_baseline import (
        _settle_pending,
        action_failure_from_events,
        choose_action,
    )

    from app.application.agent_job_service import AgentJobWorker
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.config import settings
    from app.domain.dynamic_branch import active_branch
    from app.domain.story_chain import (
        STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE,
        get_chain,
        list_chains,
    )
    from app.infrastructure.db.models import Event, Room, RoomCharacter
    from app.infrastructure.db.session import db_session

    report: dict[str, Any] = {
        "schema_version": "roleplay_story_chain_acceptance.v1",
        "work_item": "14.10 饰演模式新链生成策略与临时分支边界",
        "output": str(OUTPUT),
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report.update(
            {
                "passed": False,
                "error": "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收",
            }
        )
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report.update({"model": model, "provider": settings.llm_provider})
    try:
        reset_mysql_schema()
        settings.story_dynamic_branch_enabled = True
        settings.story_chain_roleplay_experiment_enabled = False
        settings.story_chain_quality_llm_enabled = False
        profile = next(
            item
            for item in ProfileService().ensure_profiles()
            if item["slot"] == "custom"
        )
        service = GameService()

        # ---------------- 饰演模式：临时发散 -> 返回主线 -> 既有结局 ----------------
        rp_room = _new_generated_room(profile, play_mode="roleplay")
        service.start(rp_room, profile_id=profile["id"])
        with db_session() as session:
            room = session.get(Room, rp_room)
            assert room is not None
            base_sheet = copy.deepcopy(room.run_sheet_json or {})
            state = copy.deepcopy(room.state_json or {})
            char = (
                session.query(RoomCharacter).filter_by(room_id=rp_room).first()
            )
            assert char is not None
            char_secret_before = str(
                (char.state_json or {}).get("secret_line") or ""
            )
            node = (base_sheet.get("key_nodes") or [])[0]
            node_id = str(node["id"])
            original_target = str((node.get("links") or [{}])[0].get("to") or "")
            state["current_node_id"] = node_id
            state["node_beats"] = {
                node_id: max(1, int(node.get("beats_required") or 1))
            }
            service.repo.update_state(session, room, state)
            state_before = copy.deepcopy(state)
        ending_ids = [
            str(item.get("id") or "")
            for item in (base_sheet.get("endings") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        protected_keys = (
            "clues",
            "conclusions",
            "flags",
            "hook_status",
            "hook_resolutions",
            "hook_events_fired",
            "hook_pending",
            "hook_meta",
            "ending_id",
            "ending",
            "ending_epilogue",
            "resolved_nodes",
            "node_beats",
            "failed_nodes",
            "node_outcomes",
            "world_clock_min",
            "clock_min",
            "case_facts",
        )
        before_values = {
            key: copy.deepcopy(state_before.get(key))
            for key in protected_keys
            if key in state_before
        }

        policy = service.room_settings(rp_room, profile["id"])
        propose_blocked = None
        ctx_block, room_block, db_block = _ctx(service, rp_room, profile["id"])
        try:
            propose_blocked = service.tools.execute(
                ctx_block,
                "propose_story_chain",
                {"action": "饰演模式不应触发持久新链", "reason": "验收"},
            )
        finally:
            db_block.__exit__(None, None, None)

        # 进入临时发散 return 分支（真实分支 Agent 生成临时节点）
        ctx_enter, room_enter, db_enter = _ctx(service, rp_room, profile["id"])
        try:
            entered = service.tools.execute(
                ctx_enter,
                "resolve_node",
                {
                    "node_id": node_id,
                    "outcome": "success",
                    "dynamic_node": {
                        "title": "临时岔路：码头旧栈桥",
                        "summary": "你们暂时离开主线去旧栈桥查看夜间灯光。",
                        "guidance": "确认栈桥灯光来源后回到原调查线。",
                    },
                },
            )
        finally:
            db_enter.__exit__(None, None, None)
        temp_entered = bool(entered.get("ok"))
        temp_node_id = str((entered.get("result") or {}).get("next") or "")
        with db_session() as session:
            room = session.get(Room, rp_room)
            branch_active = active_branch(dict(room.state_json or {}))
        temp_mode = (
            str(branch_active.get("mode")) if isinstance(branch_active, dict) else ""
        )
        branch_titles = (
            list(branch_active.get("node_titles") or [])
            if isinstance(branch_active, dict)
            else []
        )
        # 分支期间模拟临时状态写入，返回主线时必须恢复。
        exited: dict[str, Any] = {"ok": False, "error": "temp branch not entered"}
        if branch_active is not None:
            with db_session() as session:
                room = session.get(Room, rp_room)
                state = copy.deepcopy(room.state_json or {})
                state["flags"] = [
                    *list(state.get("flags") or []),
                    "temp_branch_only_flag",
                ]
                state["hook_status"] = {
                    **dict(state.get("hook_status") or {}),
                    "hook_temp_acceptance": "abandoned",
                }
                service.repo.update_state(session, room, state)
            # 真实分支 Agent 可能生成 1..N 个临时节点：沿分支节点依次结算直到返回主线。
            for _step in range(6):
                with db_session() as session:
                    room = session.get(Room, rp_room)
                    current_temp = str(
                        (room.state_json or {}).get("current_node_id") or ""
                    )
                if not current_temp or current_temp == original_target:
                    break
                ctx_exit, room_exit, db_exit = _ctx(
                    service, rp_room, profile["id"]
                )
                try:
                    step_result = service.tools.execute(
                        ctx_exit,
                        "resolve_node",
                        {"node_id": current_temp, "outcome": "success"},
                    )
                finally:
                    db_exit.__exit__(None, None, None)
                if not step_result.get("ok"):
                    exited = step_result
                    break
                exited = step_result
                with db_session() as session:
                    room = session.get(Room, rp_room)
                    if active_branch(dict(room.state_json or {})) is None:
                        break
        with db_session() as session:
            room = session.get(Room, rp_room)
            after_return = copy.deepcopy(room.state_json or {})
            base_sheet_after = copy.deepcopy(room.run_sheet_json or {})
            char = (
                session.query(RoomCharacter).filter_by(room_id=rp_room).first()
            )
            char_secret_after_branch = str(
                (char.state_json or {}).get("secret_line") or ""
            )
        restored = all(
            after_return.get(key) == value for key, value in before_values.items()
        )
        return_ok = (
            bool(exited.get("ok"))
            and str(exited.get("result", {}).get("next") or "") == original_target
            and active_branch(after_return) is None
            and restored
            and base_sheet_after == base_sheet
            and char_secret_after_branch == char_secret_before
        )

        # 继续以真实模型推进到既有结局（非分支生成结局）
        max_turns = 18
        ending_error = ""
        turns = 0
        event_cursor = len(service.get_events(rp_room))
        for index in range(max_turns):
            with db_session() as session:
                room = service.repo.get_room(session, rp_room)
                state_now = dict(room.state_json or {})
                if room.status == "ended" or state_now.get("ending_id"):
                    break
                sheet_now = copy.deepcopy(room.run_sheet_json or {})
            action, choice = choose_action(sheet_now, state_now, index)
            try:
                view = service.act(
                    rp_room, action, profile_id=profile["id"], choice=choice
                )
                _settle_pending(service, rp_room, profile, view)
            except Exception as exc:  # noqa: BLE001
                ending_error = str(exc)[:300]
                break
            turns += 1
            events = service.get_events(rp_room)
            failure = action_failure_from_events(events[event_cursor:])
            event_cursor = len(events)
            if failure:
                ending_error = failure
                break
        with db_session() as session:
            room = session.get(Room, rp_room)
            final_state = copy.deepcopy(room.state_json or {})
            char = (
                session.query(RoomCharacter).filter_by(room_id=rp_room).first()
            )
            char_secret_final = str(
                (char.state_json or {}).get("secret_line") or ""
            )
            fallback_count = len(
                list(
                    session.scalars(
                        select(Event).where(
                            Event.room_id == rp_room, Event.type == "llm.fallback"
                        )
                    ).all()
                )
            )
        ending_id = str(final_state.get("ending_id") or "")
        existing_ending_reached = ending_id in set(ending_ids)
        branch_history = (
            (final_state.get("dynamic_branch") or {}).get("history") or []
        )
        temp_summary = " ".join(
            str(item.get("summary") or "")
            for item in branch_history
            if isinstance(item, dict)
        )
        roleplay_checks = {
            "policy_disabled_persistent_chain": policy.get("story_chain_enabled")
            is False
            and policy.get("story_chain_disabled_code")
            == STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE,
            "propose_story_chain_blocked": bool(
                propose_blocked and propose_blocked.get("ok") is False
            )
            and STORY_CHAIN_DISABLED_FOR_PLAY_MODE_CODE
            in str((propose_blocked or {}).get("error") or ""),
            "temporary_branch_entered_return_mode": temp_entered
            and temp_mode == "return",
            "temporary_return_restores_mainline": return_ok,
            "temp_summary_retained": bool(temp_summary.strip())
            and (
                any(title and title in temp_summary for title in branch_titles)
                or "临时岔路" in temp_summary
                or "码头旧栈桥" in temp_summary
                or "回到主线" in temp_summary
            ),
            "existing_ending_reached": existing_ending_reached,
            "secret_line_untouched": char_secret_final == char_secret_before,
            "no_llm_fallback": fallback_count == 0 and not ending_error,
        }

        # ---------------- 调查模式：异步新链生成与质量审查 ----------------
        inv_room = _new_generated_room(profile, play_mode="investigation")
        service.start(inv_room, profile_id=profile["id"])
        with db_session() as session:
            room = session.get(Room, inv_room)
            assert room is not None
            sheet = copy.deepcopy(room.run_sheet_json or {})
            state = copy.deepcopy(room.state_json or {})
            inv_node_id = str((sheet.get("key_nodes") or [{}])[0].get("id") or "")
            state["current_node_id"] = inv_node_id
            state["node_beats"] = {inv_node_id: 1}
            service.repo.update_state(session, room, state)
        ctx_inv, room_inv, db_inv = _ctx(service, inv_room, profile["id"])
        try:
            triggered = service.tools.execute(
                ctx_inv,
                "propose_story_chain",
                {
                    "action": "沿码头走私灯油暗线生成新的调查主线",
                    "reason": "14.10 调查模式验收",
                },
            )
        finally:
            db_inv.__exit__(None, None, None)
        chain_id = str((triggered.get("result") or {}).get("chain_id") or "")
        worker = AgentJobWorker(interval=0.1)
        processed = False
        deadline = time.time() + 120
        while time.time() < deadline:
            worker.run_once()
            with db_session() as session:
                room = session.get(Room, inv_room)
                state = dict(room.state_json or {})
                record = get_chain(state, chain_id) if chain_id else None
                if record is not None and str(record.get("status") or "") in {
                    "active",
                    "failed",
                    "cancelled",
                }:
                    processed = True
                    break
            if not chain_id:
                break
            time.sleep(0.5)
        with db_session() as session:
            room = session.get(Room, inv_room)
            inv_state = copy.deepcopy(room.state_json or {})
            inv_chain = get_chain(inv_state, chain_id) if chain_id else None
            inv_jobs = list(
                session.scalars(
                    select(Event).where(
                        Event.room_id == inv_room,
                        Event.type.in_(["story.chain.ready", "story.chain.failed"]),
                    )
                ).all()
            )
        inv_quality = (
            (inv_chain or {}).get("quality_report")
            if isinstance((inv_chain or {}).get("quality_report"), dict)
            else {}
        )
        investigation_checks = {
            "propose_queued": bool(triggered.get("ok"))
            and bool((triggered.get("result") or {}).get("queued")),
            "async_chain_processed": processed
            and inv_chain is not None
            and str(inv_chain.get("status") or "") == "active",
            "chain_quality_gate_present": bool(inv_quality)
            and inv_quality.get("passed") is True,
            "chain_event_recorded": any(
                event.type == "story.chain.ready" for event in inv_jobs
            ),
        }
        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key),
            **{f"roleplay.{k}": v for k, v in roleplay_checks.items()},
            **{f"investigation.{k}": v for k, v in investigation_checks.items()},
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "roleplay": {
                    "room_id": rp_room,
                    "policy": {
                        "story_chain_enabled": policy.get("story_chain_enabled"),
                        "story_chain_can_enable": policy.get(
                            "story_chain_can_enable"
                        ),
                        "story_chain_disabled_code": policy.get(
                            "story_chain_disabled_code"
                        ),
                        "temporary_branch_enabled": policy.get(
                            "temporary_branch_enabled"
                        ),
                    },
                    "propose_blocked": propose_blocked,
                    "temp_branch": {
                        "entered": temp_entered,
                        "mode": temp_mode,
                        "returned": bool(exited.get("ok")),
                        "return_target": (exited.get("result") or {}).get("next"),
                        "branch_titles": branch_titles,
                        "restored_canon_state": restored,
                    },
                    "ending": {
                        "ending_id": ending_id,
                        "existing_ending_ids": ending_ids,
                        "existing_ending_reached": existing_ending_reached,
                        "turns_after_return": turns,
                        "error": ending_error,
                    },
                    "secret_line_untouched": char_secret_final == char_secret_before,
                    "fallback_events": fallback_count,
                },
                "investigation": {
                    "room_id": inv_room,
                    "triggered": triggered,
                    "chain_id": chain_id,
                    "processed": processed,
                    "chain": {
                        "chain_id": (inv_chain or {}).get("chain_id"),
                        "mode": (inv_chain or {}).get("mode"),
                        "status": (inv_chain or {}).get("status"),
                        "quality_report": inv_quality,
                        "node_ids": list((inv_chain or {}).get("node_ids") or []),
                    },
                    "events": [event.type for event in inv_jobs],
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            }
        )
    _write(report)
    print(
        json.dumps(
            {
                "passed": report.get("passed"),
                "checks": report.get("checks"),
                "error": report.get("error"),
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
