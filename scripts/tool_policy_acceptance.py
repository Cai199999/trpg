#!/usr/bin/env python3
"""P1-2 工具权限元数据与统一 Policy Guard 真实模型验收（deepseek-flash）。

覆盖：
- 真实 deepseek-flash 新房间行动产生工具调用（check_skill/resolve_node 等）；
- 每次工具调用都经 ToolPolicyGuard，trace/snapshot/agent_run tool_loop checkpoint
  均记录完整权限元数据且 allowed=true；
- 同一真实房间上下文验证越权（不可见工具）、错误阶段、未确认三类拒绝路径与
  幂等重试（重复调用复用结果，不重复执行 handler）；
- 处理器插件拆分摘要（combat/items/branching）可查询。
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
    ROOT / "data" / "golden" / "eval" / "tool_policy_acceptance_20261230.json"
)


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _inline_character() -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    sheet["name"] = "权限验收调查员"
    return {"source": "inline", "sheet": sheet}


def _policy_complete(policy: Any) -> bool:
    if not isinstance(policy, dict):
        return False
    required = (
        "allowed",
        "access",
        "idempotent",
        "risk_level",
        "visibility",
        "allowed_agents",
        "allowed_phases",
        "requires_confirmation",
        "confirmed",
        "agent",
        "phase",
    )
    return all(key in policy for key in required) and policy.get("allowed") is True


def main() -> int:
    from app.application.agent_runtime_service import AgentRuntimeService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    report: dict[str, Any] = {
        "schema_version": "tool_policy_acceptance.v1",
        "work_item": "P1-2 工具注册插件化与统一权限元数据",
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
                module_id="lighthouse_30",
                character=_inline_character(),
                dm_mode=False,
                visibility="public",
            )
        )
        service = GameService()
        runtime = AgentRuntimeService()
        started = time.perf_counter()
        service.start(room_id, profile_id=profile["id"])
        start_elapsed = round((time.perf_counter() - started) * 1000, 1)

        actions = [
            "我检查地下室铁门的门锁与抓痕，用力撬开铁门",
            "我调查守塔人的日志，寻找红白黑顺序的记录",
        ]
        action_log: list[dict[str, Any]] = []
        before_events = len(service.get_events(room_id))
        for action in actions:
            action_started = time.perf_counter()
            error = ""
            try:
                service.act(room_id, action, profile_id=profile["id"])
            except Exception as exc:  # noqa: BLE001 - 验收如实记录
                error = str(exc)
            elapsed = round((time.perf_counter() - action_started) * 1000, 1)
            events = service.get_events(room_id)
            action_log.append(
                {
                    "action": action,
                    "elapsed_ms": elapsed,
                    "error": error,
                    "new_tool_calls": sum(
                        1
                        for event in events[before_events:]
                        if event.get("type") == "agent.tool_call"
                    ),
                }
            )
            before_events = len(events)
            if error:
                break
            tool_events = [
                event for event in events if event.get("type") == "agent.tool_call"
            ]
            if tool_events:
                break

        events = service.get_events(room_id)
        tool_trace = [
            {
                "tool": (event.get("payload") or {}).get("tool"),
                "args": (event.get("payload") or {}).get("args"),
                "ok": (event.get("payload") or {}).get("ok"),
                "error": (event.get("payload") or {}).get("error"),
                "code": (event.get("payload") or {}).get("code"),
                "idempotent_replay": (
                    event.get("payload") or {}
                ).get("idempotent_replay"),
                "policy": (event.get("payload") or {}).get("policy"),
            }
            for event in events
            if event.get("type") == "agent.tool_call"
        ]
        snapshots = service.list_turn_snapshots(room_id, profile["id"])
        action_snapshots = [
            item for item in snapshots if (item.get("payload") or {}).get("entry_kind") == "action"
        ]
        snapshot_tool_calls: list[dict[str, Any]] = []
        for snapshot in action_snapshots:
            for call in (snapshot.get("payload") or {}).get("tool_calls") or []:
                snapshot_tool_calls.append(
                    {
                        "tool": call.get("tool"),
                        "ok": call.get("ok"),
                        "error": call.get("error"),
                        "code": call.get("code"),
                        "policy": call.get("policy"),
                    }
                )
        runs = runtime.list_runs(room_id=room_id, kind="action", limit=10)
        run_details = [
            runtime.get_run_detail(run["id"])
            for run in runs
            if run["id"]
        ]
        run_details = [item for item in run_details if item is not None]
        checkpoint_tool_calls: list[dict[str, Any]] = []
        replay_ok = True
        for detail in run_details:
            tool_loop = (
                ((detail.get("state") or {}).get("artifacts") or {}).get("tool_loop")
                or {}
            )
            for call in tool_loop.get("tool_calls") or []:
                checkpoint_tool_calls.append(
                    {
                        "tool": call.get("tool"),
                        "ok": call.get("ok"),
                        "error": call.get("error"),
                        "code": call.get("code"),
                        "idempotent_replay": call.get("idempotent_replay"),
                        "policy": call.get("policy"),
                    }
                )
            replay = runtime.replay_run(detail["id"])
            replay_ok = replay_ok and bool((replay or {}).get("replay_ok"))

        # ---- 同一真实房间上下文：Policy Guard 拒绝/幂等验证 ----
        def _ctx(**overrides):
            db = db_session()
            session = db.__enter__()
            room = service.repo.get_room(session, room_id)
            member = service.repo.get_member(session, room_id)
            ruleset, pack = service._resolve_room_ruleset(session, room)
            ctx = service._tool_context(
                session, room, member, ruleset, pack, **overrides
            )
            return ctx, db

        denied_invisible: dict[str, Any] = {}
        denied_phase: dict[str, Any] = {}
        denied_confirmation: dict[str, Any] = {}
        idempotent: dict[str, Any] = {}
        ctx, db = _ctx(agent_id="ai_player")
        try:
            result = service.tools.execute(
                ctx, "send_gm_note", {"text": "不可见工具越权检查"}
            )
            denied_invisible = {
                "ok": result.get("ok"),
                "code": result.get("code"),
                "policy": result.get("policy"),
            }
        finally:
            db.__exit__(None, None, None)
        ctx, db = _ctx(phase="narrate")
        try:
            result = service.tools.execute(
                ctx, "resolve_node", {"node_id": "kn_01", "outcome": "pending"}
            )
            denied_phase = {
                "ok": result.get("ok"),
                "code": result.get("code"),
                "policy": result.get("policy"),
            }
        finally:
            db.__exit__(None, None, None)
        ctx, db = _ctx(confirmation_confirmed=False)
        try:
            with db_session() as state_session:
                room_now = state_session.get(Room, room_id)
                node_id = str(
                    ((room_now.state_json or {}).get("current_node_id") or "kn_01")
                )
            result = service.tools.execute(
                ctx,
                "resolve_node",
                {"node_id": node_id, "outcome": "pending"},
            )
            denied_confirmation = {
                "ok": result.get("ok"),
                "code": result.get("code"),
                "policy": result.get("policy"),
            }
        finally:
            db.__exit__(None, None, None)

        ctx, db = _ctx()
        try:
            first = service.tools.execute(
                ctx,
                "roll_dice",
                {"expr": "1d100", "idempotency_key": "acceptance-roll"},
            )
            second = service.tools.execute(
                ctx,
                "roll_dice",
                {"expr": "1d100", "idempotency_key": "acceptance-roll"},
            )
            idempotent = {
                "first_ok": first.get("ok"),
                "first_result": first.get("result"),
                "second_ok": second.get("ok"),
                "second_result": second.get("result"),
                "second_replay": bool(second.get("idempotent_replay")),
                "first_policy_allowed": bool(
                    (first.get("policy") or {}).get("allowed")
                ),
                "idempotent_meta": (first.get("policy") or {}).get("idempotent"),
            }
        finally:
            db.__exit__(None, None, None)

        plugins = service.tools.tool_plugins()
        with db_session() as session:
            room = session.get(Room, room_id)
            state = dict(room.state_json or {})

        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key),
            "room_started": bool(state.get("current_node_id")),
            "actions_completed": bool(action_log)
            and all(not item["error"] for item in action_log),
            "tool_calls_recorded": bool(tool_trace),
            "all_trace_tool_calls_policy_allowed": bool(tool_trace)
            and all(
                _policy_complete(item.get("policy")) and item.get("ok")
                for item in tool_trace
            ),
            "snapshot_tool_calls_policy_complete": bool(snapshot_tool_calls)
            and all(
                _policy_complete(item.get("policy"))
                for item in snapshot_tool_calls
            ),
            "runtime_checkpoint_tool_calls_policy_complete": bool(
                checkpoint_tool_calls
            )
            and all(
                _policy_complete(item.get("policy"))
                for item in checkpoint_tool_calls
            )
            and replay_ok,
            "denied_invisible_tool": denied_invisible.get("ok") is False
            and denied_invisible.get("code") == "TOOL_NOT_VISIBLE",
            "denied_wrong_phase": denied_phase.get("ok") is False
            and denied_phase.get("code") == "TOOL_PHASE_NOT_ALLOWED",
            "denied_confirmation_required": denied_confirmation.get("ok") is False
            and denied_confirmation.get("code") == "TOOL_CONFIRMATION_REQUIRED",
            "idempotent_retry_replay": idempotent.get("first_ok") is True
            and idempotent.get("second_ok") is True
            and idempotent.get("second_replay") is True
            and idempotent.get("first_result") == idempotent.get("second_result")
            and idempotent.get("idempotent_meta") is True,
            "plugins_mounted": {item["plugin_id"] for item in plugins}
            == {"combat", "items", "branching"},
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "room": {
                    "room_id": room_id,
                    "ruleset_id": "custom_d100",
                    "module_id": "lighthouse_30",
                    "start_elapsed_ms": start_elapsed,
                    "current_node_id": state.get("current_node_id"),
                    "clues": list(state.get("clues") or []),
                },
                "actions": action_log,
                "tool_trace": tool_trace,
                "snapshot_tool_calls": snapshot_tool_calls[:20],
                "runtime_checkpoint_tool_calls": checkpoint_tool_calls[:20],
                "policy_negative_checks": {
                    "invisible_tool": denied_invisible,
                    "wrong_phase": denied_phase,
                    "confirmation_required": denied_confirmation,
                    "idempotent_retry": idempotent,
                },
                "plugins": plugins,
            }
        )
    except Exception as exc:  # noqa: BLE001
        import traceback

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
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
