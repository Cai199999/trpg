#!/usr/bin/env python3
"""P1-1 Agent Runtime 显式状态机真实模型验收（deepseek-flash）。

覆盖两间真实新房间：
1. AI 主持房间：真实模型完成开局与多轮行动/检定/线索/结局，验证每个行动
   对应一条显式节点图 run（load_context → plan → tool_loop → validate →
   narrate → persist）、checkpoint/重放/调试快照，以及中断 run 的恢复路径；
2. 人类 KP + AI 辅助房间：真实玩家行动走同一运行时，真实模型提供 KP 辅助
   建议并由 KP 采纳发送，验证行动/工具/快照/运行时正常。

同时记录运行时开启与关闭对照回合的延迟/相位耗时，用于性能对比说明。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
import traceback
from datetime import timedelta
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
    / "agent_runtime_acceptance_20261230.json"
)


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _inline_character(name: str = "验收调查员") -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    sheet["name"] = name
    return {"source": "inline", "sheet": sheet}


def _ensure_second_profile() -> int:
    from sqlalchemy import select

    from app.infrastructure.db.models import Profile
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "accept_runtime_p2"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="accept_runtime_p2",
                family="custom",
                display_name="验收玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return int(profile.id)


NODE_ACTIONS: dict[str, tuple[tuple[str, str | None], ...]] = {
    "kn_01": (
        ("我检查地下室铁门的门锁与抓痕，用力撬开铁门", None),
        ("我做一次运动检定，用力量把地下室铁门推开", None),
        ("我借着手电光查看门轴，试着把地下室铁门撬开一条缝", None),
    ),
    "kn_02": (
        ("我调查守塔人的日志，寻找红白黑顺序的记录", None),
        ("我做一次调查检定，仔细阅读守塔人的日志", None),
        ("我翻开泡水的守塔人日志，寻找控制台操作顺序", None),
    ),
    "kn_02b": (
        ("我追查后门的湿脚印，沿楼梯寻找守塔人踪迹", None),
        ("我做一次调查检定，检查后门脚印通向哪里", None),
    ),
    "kn_03": (
        ("我点亮灯塔控制台，按日志顺序拨动开关", None),
        ("我做一次神秘学检定，辨认控制台开关的正确顺序", None),
        ("我检查灯塔控制台并尝试点亮它", None),
    ),
    "kn_04": (
        ("我下到海蚀洞查看回声和石壁上的抓痕", None),
        ("我做一次调查检定，观察海蚀洞里的敲击声来源", None),
        ("我沿着崖壁下到海蚀洞继续查看", None),
    ),
    "kn_05": (
        ("我熄灭灯塔，放走下面的东西", None),
        ("我打碎灯芯，结束这一切", None),
        ("我关闭灯塔总闸，让灯彻底熄灭", None),
    ),
}


def _next_action(state: dict[str, Any], attempt: int) -> tuple[str, str | None]:
    node_id = str(state.get("current_node_id") or "")
    variants = NODE_ACTIONS.get(node_id)
    if not variants:
        return (
            f"我围绕当前场景继续调查并推进线索（第 {attempt + 1} 次尝试）",
            None,
        )
    action, choice = variants[attempt % len(variants)]
    if attempt >= len(variants):
        # 避免相同/相似行动触发重复回合短路；补充不同角度的措辞。
        action = f"{action}（换一种方式再试一次，第 {attempt + 1} 次）"
    return action, choice


def _room_snapshot(service, room_id: int) -> tuple[dict[str, Any], dict[str, Any], str]:
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = service.repo.get_room(session, room_id)
        assert room is not None
        return (
            copy.deepcopy(dict(room.state_json or {})),
            copy.deepcopy(dict(room.run_sheet_json or {})),
            str(room.status or ""),
        )


def _latest_snapshot(room_id: int, turn_id: str) -> dict[str, Any]:
    from sqlalchemy import select

    from app.infrastructure.db.models import TurnSnapshot
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        row = session.scalar(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id, TurnSnapshot.turn_id == turn_id)
            .order_by(TurnSnapshot.id.desc())
            .limit(1)
        )
        return copy.deepcopy(dict(row.payload_json or {})) if row is not None else {}


def _latest_room_snapshot(room_id: int) -> dict[str, Any]:
    from sqlalchemy import select

    from app.infrastructure.db.models import TurnSnapshot
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        row = session.scalar(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id)
            .order_by(TurnSnapshot.id.desc())
            .limit(1)
        )
        return copy.deepcopy(dict(row.payload_json or {})) if row is not None else {}


def _create_stale_run(
    runtime, room_id: int, tag: str
) -> int:
    """在真实房间内模拟一条进程崩溃遗留的 running run（等待下一行动回收）。"""
    from app.infrastructure.db.models import AgentRun, utcnow
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        run = runtime.create_run(
            session,
            room_id=room_id,
            turn_id=f"crash-{tag}",
            input_payload={"text": "进程中断前的未完成行动", "simulated_crash": True},
            timeout_seconds=3600,
        )
        run_id = int(run.id)
        old = utcnow() - timedelta(seconds=600)
        run.locked_at = old
        run.updated_at = old
        run.started_at = old
    return run_id


def _verify_recovery(runtime, room_id: int, stale_run_id: int, tag: str) -> dict[str, Any]:
    """真实 act 已触发回收：验证 interrupted -> resume -> 推进 -> 短路重放。"""
    from app.domain.agent_runtime import LOAD_CONTEXT, PLAN

    detail = runtime.get_run_detail(stale_run_id)
    assert detail is not None
    recovered_status = detail["status"]
    recovered_error = (detail.get("error") or {}).get("code")
    resumed = runtime.resume_run(stale_run_id, reason=f"{tag} 崩溃恢复")
    resumed_state = runtime.complete_node(
        stale_run_id,
        LOAD_CONTEXT,
        artifact={"recovery": "resumed_after_crash", "tag": tag},
    )
    short = runtime.short_circuit(
        stale_run_id,
        PLAN,
        reason="acceptance_recovery_done",
        artifact={"recovery": "resumed_after_crash"},
    )
    replay = runtime.replay_run(stale_run_id)
    return {
        "stale_run_id": stale_run_id,
        "recovered_status": recovered_status,
        "recovered_error_code": recovered_error,
        "resume_node": (resumed or {}).get("current_node"),
        "after_load_node": resumed_state.get("current_node"),
        "final_status": short.get("status"),
        "final_outcome": short.get("outcome"),
        "replay_ok": bool((replay or {}).get("replay_ok")),
        "events": [
            item["event"]
            for item in ((replay or {}).get("checkpoints") or [])
        ],
    }


def _play_room(
    service,
    runtime,
    room_id: int,
    profile_id: int,
    *,
    label: str,
    max_turns: int,
    action_reporter,
    control_turn: int | None = None,
) -> dict[str, Any]:
    from app.application.agent_runtime_service import AgentRuntimeService
    from app.application.room_service import RoomService
    from app.config import settings
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session
    from scripts.story_tier_baseline import (
        _settle_pending,
        action_failure_from_events,
    )

    stale_id = _create_stale_run(runtime, room_id, label)
    action_log: list[dict[str, Any]] = []
    run_ids: list[int] = []
    control: dict[str, Any] = {}
    error = ""
    event_cursor = len(service.get_events(room_id))
    attempt_by_node: dict[str, int] = {}
    for turn in range(max_turns):
        state, _sheet, status = _room_snapshot(service, room_id)
        if status == "ended" or state.get("ending_id"):
            break
        node_id = str(state.get("current_node_id") or "")
        attempt = attempt_by_node.get(node_id, 0)
        action, choice = _next_action(state, attempt)
        attempt_by_node[node_id] = attempt + 1
        runtime_enabled = turn != control_turn
        previous_setting = settings.agent_runtime_enabled
        settings.agent_runtime_enabled = runtime_enabled
        before_runs = {
            item["id"] for item in runtime.list_runs(room_id=room_id, limit=100)
        }
        if not runtime_enabled:
            # 运行关闭时只验证旧执行路径；不影响后续真实回合的运行时观测。
            settings.agent_runtime_enabled = False
        started = time.perf_counter()
        error = ""
        view = None
        try:
            view = service.act(
                room_id,
                action,
                profile_id=profile_id,
                choice=choice,
            )
            view = _settle_pending(
                service,
                room_id,
                {"id": profile_id},
                view,
            )
        except Exception as exc:  # noqa: BLE001 - 验收如实记录
            error = str(exc)
        elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
        settings.agent_runtime_enabled = previous_setting
        events = service.get_events(room_id)
        if not error:
            error = action_failure_from_events(events[event_cursor:])
        event_cursor = len(events)
        after_state, _sheet, after_status = _room_snapshot(service, room_id)
        if runtime_enabled:
            new_runs = [
                item
                for item in runtime.list_runs(room_id=room_id, limit=100)
                if item["id"] not in before_runs
            ]
            run_ids.extend(int(item["id"]) for item in new_runs)
        else:
            new_runs = [
                item
                for item in runtime.list_runs(room_id=room_id, limit=100)
                if item["id"] not in before_runs
            ]
        current_runs = [
            runtime.get_run_detail(int(item["id"]))
            for item in new_runs
            if item["kind"] == "action"
        ]
        current_runs = [item for item in current_runs if item is not None]
        snapshots = [
            snapshot
            for snapshot in (
                _latest_snapshot(room_id, run["turn_id"])
                for run in current_runs
            )
            if snapshot
        ]
        if not snapshots:
            fallback_snapshot = _latest_room_snapshot(room_id)
            if fallback_snapshot:
                snapshots = [fallback_snapshot]
        entry = {
            "turn": turn + 1,
            "action": action,
            "choice": choice,
            "runtime_enabled": runtime_enabled,
            "error": error,
            "elapsed_ms": elapsed_ms,
            "node_before": node_id,
            "node_after": after_state.get("current_node_id"),
            "ending_id": after_state.get("ending_id"),
            "room_status": after_status,
            "clues_count": len(after_state.get("clues") or []),
            "runtime_runs": [
                {
                    "run_id": run["id"],
                    "status": run["status"],
                    "current_node": run["current_node"],
                    "state_version": run["state_version"],
                    "outcome": run["summary"].get("outcome"),
                    "completed_nodes": run["summary"].get("completed_nodes"),
                    "checkpoint_count": run["checkpoint_seq"],
                }
                for run in current_runs
            ],
            "snapshot_phase_timings_ms": {
                "plan_ms": (
                    (snapshots[-1].get("extra") or {})
                    .get("phase_timings_ms", {})
                    .get("plan_ms")
                    if snapshots
                    else None
                ),
                "narrate_ms": (
                    (snapshots[-1].get("extra") or {})
                    .get("phase_timings_ms", {})
                    .get("narrate_ms")
                    if snapshots
                    else None
                ),
                "total_ms": (
                    (snapshots[-1].get("extra") or {})
                    .get("phase_timings_ms", {})
                    .get("total_ms")
                    if snapshots
                    else None
                ),
            },
            "snapshot_tool_calls": (
                [str(item.get("tool") or "") for item in (snapshots[-1].get("tool_calls") or [])]
                if snapshots
                else []
            ),
            "snapshot_has_runtime": bool(
                snapshots
                and ((snapshots[-1].get("extra") or {}).get("agent_runtime") or {}).get("run_id")
            ),
        }
        action_log.append(entry)
        action_reporter(entry)
        if not runtime_enabled:
            control = entry
        if error or after_state.get("ending_id") or after_status == "ended":
            break
    recovery = _verify_recovery(runtime, room_id, stale_id, label)
    state, run_sheet, status = _room_snapshot(service, room_id)
    events = service.get_events(room_id)
    runs = [
        runtime.get_run_detail(run_id)
        for run_id in run_ids
        if runtime.get_run_detail(run_id) is not None
    ]
    all_room_runs = runtime.list_runs(room_id=room_id, kind="action", limit=100)
    replays = [runtime.replay_run(run["id"]) for run in runs]
    snapshots = [
        _latest_snapshot(room_id, run["turn_id"]) for run in runs
    ]
    snapshots = [item for item in snapshots if item]
    tool_call_events = [
        event for event in events if event.get("type") == "agent.tool_call"
    ]
    checks_resolved = [
        event for event in events if event.get("type") == "check.resolved"
    ]
    clues = list(state.get("clues") or [])
    ending_id = state.get("ending_id")
    if not ending_id:
        ending_event = next(
            (
                event
                for event in reversed(events)
                if event.get("type") == "ending.reached"
            ),
            None,
        )
        ending_id = (
            (ending_event.get("payload") or {}).get("ending_id")
            if ending_event
            else None
        )
    snapshot_runtime_runs = {
        int(
            ((item.get("extra") or {}).get("agent_runtime") or {}).get("run_id")
            or 0
        )
        for item in snapshots
    }
    snapshot_tool_calls = sum(
        len(item.get("tool_calls") or [])
        for item in snapshots
        if isinstance(item.get("tool_calls"), list)
    )
    report = {
        "label": label,
        "room_id": room_id,
        "room_status": status,
        "current_node": state.get("current_node_id"),
        "ending_id": ending_id,
        "ending_reached": bool(ending_id) or status == "ended",
        "clues": clues,
        "action_log": action_log,
        "control_turn": control or None,
        "recovery": recovery,
        "runtime": {
            "all_room_runs": len(all_room_runs),
            "primary_run_ids": run_ids,
            "completed_runs": sum(
                1 for run in runs if run["status"] == "completed"
            ),
            "full_graph_runs": sum(
                1
                for run in runs
                if run["summary"].get("completed_nodes")
                == [
                    "load_context",
                    "plan",
                    "tool_loop",
                    "validate",
                    "narrate",
                    "persist",
                ]
            ),
            "replay_ok_runs": sum(
                1 for replay in replays if replay and replay.get("replay_ok")
            ),
            "checkpoint_counts": [run["checkpoint_seq"] for run in runs],
            "snapshots": len(snapshots),
            "snapshots_with_runtime": sum(
                1 for run_id in snapshot_runtime_runs if run_id
            ),
            "snapshot_tool_calls": snapshot_tool_calls,
            "tool_call_events": len(tool_call_events),
        },
        "events": {
            "narrative_completed": sum(
                1 for event in events if event.get("type") == "narrative.completed"
            ),
            "check_resolved": len(checks_resolved),
            "check_resolved_with_state": sum(
                1
                for event in checks_resolved
                if "state" in (event.get("payload") or {})
            ),
            "llm_fallback": sum(
                1 for event in events if event.get("type") == "llm.fallback"
            ),
        },
        "error": error,
    }
    return report


def _scenario_ai_host(service, runtime, profile: dict) -> dict[str, Any]:
    from app.application.room_service import RoomCreateSpec, RoomService

    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character=_inline_character("AI主持验收调查员"),
            dm_mode=False,
            visibility="public",
        )
    )
    start_error = ""
    start_started = time.perf_counter()
    try:
        service.start(room_id, profile_id=profile["id"])
    except Exception as exc:  # noqa: BLE001
        start_error = str(exc)
    start_elapsed = round((time.perf_counter() - start_started) * 1000, 1)
    if start_error:
        return {
            "label": "ai_host",
            "room_id": room_id,
            "start_error": start_error,
            "ai_host": True,
        }
    report = _play_room(
        service,
        runtime,
        room_id,
        profile["id"],
        label="ai_host",
        max_turns=12,
        action_reporter=lambda item: print(
            f"[ai_host] turn={item['turn']} node={item['node_after']} "
            f"ending={item['ending_id']} runtime={item['runtime_enabled']} "
            f"runs={len(item['runtime_runs'])} elapsed={item['elapsed_ms']}ms "
            f"error={item['error'][:80]}",
            flush=True,
        ),
        control_turn=1,
    )
    report.update(
        {
            "ai_host": True,
            "start_error": start_error,
            "start_elapsed_ms": start_elapsed,
        }
    )
    return report


def _scenario_human_kp(service, runtime, profile: dict) -> dict[str, Any]:
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    player_id = _ensure_second_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character=None,
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(room_id, player_id, None)
    RoomService().set_room_character(
        room_id, player_id, _inline_character("人类KP验收玩家")
    )
    with db_session() as session:
        member = GameRepository().get_member_by_profile(session, room_id, player_id)
        member_id = int(member.id)
    service.decide_member_character(room_id, profile["id"], member_id, approve=True)
    RoomService().set_ready(room_id, player_id, True)
    start_started = time.perf_counter()
    start_error = ""
    try:
        service.start(room_id, profile_id=profile["id"])
    except Exception as exc:  # noqa: BLE001
        start_error = str(exc)
    start_elapsed = round((time.perf_counter() - start_started) * 1000, 1)
    if start_error:
        return {
            "label": "human_kp_assist",
            "room_id": room_id,
            "start_error": start_error,
            "dm_mode": True,
        }
    report = _play_room(
        service,
        runtime,
        room_id,
        player_id,
        label="human_kp_assist",
        max_turns=12,
        action_reporter=lambda item: print(
            f"[human_kp] turn={item['turn']} node={item['node_after']} "
            f"ending={item['ending_id']} runs={len(item['runtime_runs'])} "
            f"elapsed={item['elapsed_ms']}ms error={item['error'][:80]}",
            flush=True,
        ),
        control_turn=None,
    )
    assist_started = time.perf_counter()
    assist = service.gm_assist(
        room_id,
        profile["id"],
        [
            {
                "role": "user",
                "content": (
                    "玩家刚完成一次调查行动。作为人类 KP，我下一步怎样推进"
                    "更自然，同时保持灯塔的压迫感？"
                ),
            }
        ],
    )
    assist_elapsed = round((time.perf_counter() - assist_started) * 1000, 1)
    adopted = f"（KP 依据 AI 辅助推进）{str(assist.get('reply') or '')[:240]}"
    service.gm_assist_send(
        room_id,
        profile["id"],
        adopted,
        assist_seq=assist.get("event_seq"),
    )
    report.update(
        {
            "dm_mode": True,
            "player_profile_id": player_id,
            "start_error": start_error,
            "start_elapsed_ms": start_elapsed,
            "gm_assist": {
                "source": assist.get("source"),
                "elapsed_ms": assist_elapsed,
                "reply_preview": str(assist.get("reply") or "")[:240],
                "event_seq": assist.get("event_seq"),
                "adopted": True,
            },
        }
    )
    return report


def _perf_summary(ai_report: dict[str, Any]) -> dict[str, Any]:
    on_actions = [
        item
        for item in ai_report.get("action_log") or []
        if item.get("runtime_enabled") and not item.get("error")
    ]
    control = ai_report.get("control_turn") or {}
    on_mean = (
        round(
            sum(float(item["elapsed_ms"]) for item in on_actions)
            / len(on_actions),
            1,
        )
        if on_actions
        else None
    )
    control_ms = control.get("elapsed_ms") if control else None
    return {
        "runtime_on_turns": len(on_actions),
        "runtime_on_mean_elapsed_ms": on_mean,
        "runtime_on_total_phase_ms": [
            (item.get("snapshot_phase_timings_ms") or {}).get("total_ms")
            for item in on_actions
        ],
        "runtime_off_control": (
            {
                "turn": control.get("turn"),
                "elapsed_ms": control_ms,
                "phase_ms": control.get("snapshot_phase_timings_ms"),
                "runtime_runs_created": len(control.get("runtime_runs") or []),
            }
            if control
            else None
        ),
        "note": (
            "真实模型延迟受推理 token/网络波动影响；关闭对照回合仅用于给出"
            "同一房间内运行时开销/相位耗时的量级参考，不代表严格同题 A/B。"
        ),
    }


def main() -> int:
    from app.application.agent_runtime_service import AgentRuntimeService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.config import settings

    report: dict[str, Any] = {
        "schema_version": "agent_runtime_acceptance.v1",
        "work_item": "P1-1 Agent Runtime 显式状态机/图编排抽离",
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
        settings.agent_runtime_enabled = True
        profile = next(
            item
            for item in ProfileService().ensure_profiles()
            if item["slot"] == "custom"
        )
        service = GameService()
        runtime = AgentRuntimeService()

        ai_report = _scenario_ai_host(service, runtime, profile)
        human_report = _scenario_human_kp(service, runtime, profile)

        perf = _perf_summary(ai_report)

        def _room_checks(item: dict[str, Any]) -> dict[str, bool]:
            runtime_info = item.get("runtime") or {}
            events = item.get("events") or {}
            recovery = item.get("recovery") or {}
            return {
                "no_start_or_action_error": not item.get("start_error")
                and not item.get("error"),
                "ending_reached": bool(item.get("ending_reached")),
                "checks_resolved": int(events.get("check_resolved") or 0) >= 1
                and int(events.get("check_resolved_with_state") or 0) >= 1,
                "clues_gained": len(item.get("clues") or []) >= 1,
                "tool_calls_recorded": int(runtime_info.get("snapshot_tool_calls") or 0)
                >= 1,
                "runtime_runs_completed": int(runtime_info.get("completed_runs") or 0)
                >= 1,
                "runtime_full_node_graph": int(runtime_info.get("full_graph_runs") or 0)
                >= 1,
                "runtime_checkpoints": all(
                    int(count or 0) >= 7
                    for count in (runtime_info.get("checkpoint_counts") or [])
                ),
                "runtime_snapshots": int(runtime_info.get("snapshots_with_runtime") or 0)
                >= 1,
                "runtime_replay_ok": int(runtime_info.get("replay_ok_runs") or 0)
                == int(runtime_info.get("completed_runs") or 0)
                and int(runtime_info.get("completed_runs") or 0) >= 1,
                "stale_run_recovered": recovery.get("recovered_status") == "interrupted"
                and recovery.get("recovered_error_code") == "AGENT_RUN_STALE",
                "recovery_resume_and_replay": recovery.get("resume_node") == "load_context"
                and recovery.get("after_load_node") == "plan"
                and recovery.get("final_status") == "completed"
                and bool(recovery.get("replay_ok")),
            }

        ai_checks = _room_checks(ai_report)
        human_checks = _room_checks(human_report)
        human_checks["gm_assist_real_llm"] = bool(
            (human_report.get("gm_assist") or {}).get("source") == "llm_kp_assist"
            and (human_report.get("gm_assist") or {}).get("reply_preview")
        )
        ai_checks["control_runtime_disabled_no_run"] = bool(
            (perf.get("runtime_off_control") or {}).get("runtime_runs_created") == 0
        )
        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key),
            **{f"ai_host_{key}": value for key, value in ai_checks.items()},
            **{f"human_kp_{key}": value for key, value in human_checks.items()},
            "performance_comparison_recorded": perf.get(
                "runtime_on_mean_elapsed_ms"
            )
            is not None
            and (perf.get("runtime_off_control") or {}).get("elapsed_ms")
            is not None,
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "scenarios": {
                    "ai_host": ai_report,
                    "human_kp_assist": human_report,
                },
                "performance": perf,
            }
        )
    except Exception as exc:  # noqa: BLE001
        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                "traceback": traceback.format_exc()[-3000:],
            }
        )
    _write(report)
    print(
        json.dumps(
            {
                "passed": report.get("passed"),
                "checks": report.get("checks"),
                "error": report.get("error"),
                "performance": report.get("performance"),
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
