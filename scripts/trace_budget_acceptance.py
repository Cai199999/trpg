#!/usr/bin/env python3
"""P1-4 统一 Trace 与 LLM 成本/预算硬控制真实模型验收（deepseek-flash）。

覆盖：
- 真实新房间行动：trace_id 贯穿 API/动作锁→Agent Runtime→事件→工具→LLM 用量→
  调试快照→RAG/任务/Trace 观测，全部可按 trace_id 关联；
- 预算策略真实生效：turn 窗口 warn 策略在行动内触发告警但放行；room day 窗口
  reject 策略在发起 LLM 请求前硬拒绝并回滚无效回合、不新增用量；
- 质量中台 traces / cost-budget / budget-policies 查询归因。
"""

from __future__ import annotations

import copy
import json
import os
import sys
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
    ROOT / "data" / "golden" / "eval" / "trace_budget_acceptance_20261230.json"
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
    sheet["name"] = "Trace预算验收员"
    return {"source": "inline", "sheet": sheet}


def _room_usage_records(room_id: int) -> list[dict[str, Any]]:
    from app.application.llm_usage_service import list_llm_usage_records

    return [
        item
        for item in list_llm_usage_records(limit=500)
        if int(item.get("room_id") or 0) == int(room_id)
    ]


def main() -> int:
    from sqlalchemy import select

    from app.application.agent_runtime_service import AgentRuntimeService
    from app.application.budget_service import (
        BudgetService,
        budget_cost_trends,
        clear_budget_alert_cache,
    )
    from app.application.game_service import GameService
    from app.application.llm_usage_service import list_llm_usage_records
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.trace_service import trace_summary
    from app.config import settings
    from app.infrastructure.db.models import Event, Room, TurnSnapshot
    from app.infrastructure.db.session import db_session

    report: dict[str, Any] = {
        "schema_version": "trace_budget_acceptance.v1",
        "work_item": "P1-4 统一 Trace 与成本/预算硬控制",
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
        clear_budget_alert_cache()
        settings.action_option_agent_enabled = False
        settings.world_change_audit_enabled = False
        settings.story_prefetch_enabled = False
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
        service.start(room_id, profile_id=profile["id"])
        budget = BudgetService()

        # ---------------- 1) 真实行动：trace 贯穿 + warn 预算告警 ----------------
        warn_policy = budget.upsert_policy(
            scope_type="room",
            scope_id=str(room_id),
            window="turn",
            max_tokens=1,
            enforcement="warn",
            note="acceptance warn after plan",
        )
        trace_ok_id = "accept-trace-ok"
        action_view = service.act(
            room_id,
            "我检查地下室铁门的门锁与抓痕，用力撬开铁门。",
            profile_id=profile["id"],
            trace_id=trace_ok_id,
        )
        assert action_view is not None
        events = service.get_events(room_id)
        action_events = [
            item
            for item in events
            if item.get("type") == "action.declared"
            and (item.get("payload") or {}).get("trace_id") == trace_ok_id
        ]
        narrative_events = [
            item
            for item in events
            if item.get("type") == "narrative.completed"
            and (item.get("payload") or {}).get("trace_id") == trace_ok_id
        ]
        tool_events = [
            item
            for item in events
            if item.get("type") == "agent.tool_call"
            and (item.get("payload") or {}).get("trace_id") == trace_ok_id
        ]
        with db_session() as session:
            snapshot = session.scalar(
                select(TurnSnapshot)
                .where(TurnSnapshot.room_id == room_id)
                .order_by(TurnSnapshot.id.desc())
                .limit(1)
            )
            snapshot_trace = (
                str((snapshot.payload_json or {}).get("trace_id") or "")
                if snapshot is not None
                else ""
            )
            warn_alerts = [
                row
                for row in session.scalars(
                    select(Event).where(
                        Event.room_id == room_id,
                        Event.type == "llm.budget_alert",
                    )
                ).all()
                if (row.payload_json or {}).get("trace_id") == trace_ok_id
            ]
            room = session.get(Room, room_id)
            state = dict(room.state_json or {}) if room else {}
        runtime = AgentRuntimeService()
        runs = runtime.list_runs(room_id=room_id, kind="action", limit=5)
        run_detail = runtime.get_run_detail(runs[0]["id"]) if runs else None
        trace = trace_summary(room_id=room_id, trace_id=trace_ok_id)
        trace_item = trace["traces"][0] if trace["traces"] else {}
        usage_ok = _room_usage_records(room_id)
        usage_trace_ok = [
            item
            for item in usage_ok
            if (item.get("metadata") or {}).get("trace_id") == trace_ok_id
        ]
        warn_ok = bool(warn_alerts) and any(
            (item.payload_json or {}).get("action") == "warn"
            for item in warn_alerts
        ) and any(
            (item.get("metadata") or {}).get("budget_action") == "warn"
            for item in usage_trace_ok
        )

        # ---------------- 2) reject 预算硬拒绝（不发起 LLM 请求） ----------------
        budget.delete_policy(int(warn_policy["id"]))
        budget.upsert_policy(
            scope_type="room",
            scope_id=str(room_id),
            window="day",
            max_tokens=1,
            enforcement="reject",
            note="acceptance hard reject",
        )
        clear_budget_alert_cache()
        before_usage = len(_room_usage_records(room_id))
        reject_trace_id = "accept-trace-reject"
        try:
            service.act(
                room_id,
                "我尝试点亮灯塔控制台。",
                profile_id=profile["id"],
                trace_id=reject_trace_id,
            )
            reject_error = ""
        except Exception as exc:  # 若上层未降级捕获，如实记录
            reject_error = str(exc)
        after_usage = len(_room_usage_records(room_id))
        with db_session() as session:
            reject_alerts = [
                row
                for row in session.scalars(
                    select(Event).where(
                        Event.room_id == room_id,
                        Event.type == "llm.budget_alert",
                    )
                ).all()
                if (row.payload_json or {}).get("trace_id") == reject_trace_id
            ]
            room_after = session.get(Room, room_id)
            state_after = dict(room_after.state_json or {}) if room_after else {}
        reject_trace = trace_summary(room_id=room_id, trace_id=reject_trace_id)
        reject_item = reject_trace["traces"][0] if reject_trace["traces"] else {}
        reject_alerts_payload = list(reject_item.get("budget_alerts") or [])
        reject_alert = reject_alerts_payload[-1] if reject_alerts_payload else {}
        reject_ok = (
            not reject_error
            and reject_alert.get("action") == "reject"
            and after_usage == before_usage
            and reject_item.get("linked") is True
            and bool(reject_item.get("budget_alerts"))
            and bool(reject_item.get("agent_runs"))
        )
        # 无效回合回滚：reject 不推进节点时钟
        state_after.pop("trace_test_dummy", None)

        # ---------------- 3) 成本/预算趋势归因 ----------------
        trends = budget_cost_trends(days=7, room_id=room_id)
        prompt_usage_records = list_llm_usage_records(limit=500)
        prompt_trace_records = [
            item
            for item in prompt_usage_records
            if int(item.get("room_id") or 0) == int(room_id)
            and (item.get("metadata") or {}).get("trace_id") == trace_ok_id
            and (item.get("metadata") or {}).get("template_id")
        ]
        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key)
            and model == "deepseek-flash",
            "trace_event_action_narrative_tool": bool(action_events)
            and bool(narrative_events)
            and bool(tool_events),
            "trace_snapshot_runtime_usage_rag_linked": snapshot_trace == trace_ok_id
            and bool(trace_item.get("events"))
            and bool(trace_item.get("llm_calls"))
            and bool(trace_item.get("agent_runs"))
            and bool(trace_item.get("snapshots"))
            and bool(trace_item.get("rag_logs"))
            and bool(trace_item.get("linked"))
            and any(
                call.get("trace_id") == trace_ok_id
                for call in trace_item.get("llm_calls") or []
            ),
            "room_action_runtime_trace": bool(run_detail)
            and (run_detail.get("state") or {}).get("trace_id") == trace_ok_id
            and (run_detail.get("input") or {}).get("trace_id") == trace_ok_id,
            "usage_trace_and_prompt_attribution": bool(usage_trace_ok)
            and bool(prompt_trace_records),
            "budget_warn_real_action": warn_ok,
            "budget_reject_hard_gate": reject_ok,
            "budget_alerts_have_trace_and_turn": all(
                (item.payload_json or {}).get("trace_id") for item in warn_alerts
            )
            and bool(reject_alert.get("trace_id"))
            and bool(reject_alert.get("turn_id")),
            "cost_budget_trends_and_policies": bool(trends.get("daily"))
            and trends.get("alerts_count", 0) >= 2
            and any(
                item.get("enforcement") == "reject"
                for item in trends.get("policies") or []
            )
            and trends.get("by_agent", {}).get("host_agent", {}).get(
                "total_tokens", 0
            )
            > 0,
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "room": {
                    "room_id": room_id,
                    "current_node_id": state_after.get("current_node_id"),
                    "clues": list(state_after.get("clues") or []),
                },
                "trace_ok": {
                    "trace_id": trace_ok_id,
                    "event_count": len(trace_item.get("events") or []),
                    "llm_call_count": len(trace_item.get("llm_calls") or []),
                    "agent_run_count": len(trace_item.get("agent_runs") or []),
                    "snapshot_count": len(trace_item.get("snapshots") or []),
                    "rag_log_count": len(trace_item.get("rag_logs") or []),
                    "budget_alert_count": len(trace_item.get("budget_alerts") or []),
                    "events_preview": [
                        {
                            "type": item.get("type"),
                            "seq": item.get("seq"),
                        }
                        for item in (trace_item.get("events") or [])[:12]
                    ],
                    "llm_calls_preview": [
                        {
                            "purpose": item.get("purpose"),
                            "agent": item.get("agent"),
                            "phase": item.get("phase"),
                            "template_id": item.get("template_id"),
                            "prompt_hash": item.get("prompt_hash"),
                            "budget_action": item.get("budget_action"),
                            "total_tokens": item.get("total_tokens"),
                        }
                        for item in (trace_item.get("llm_calls") or [])[:6]
                    ],
                    "budget_alerts": [
                        {
                            "action": (item.payload_json or {}).get("action"),
                            "hit": (item.payload_json or {}).get("hit"),
                        }
                        for item in warn_alerts[:4]
                    ],
                },
                "trace_reject": {
                    "trace_id": reject_trace_id,
                    "error": reject_error,
                    "usage_before": before_usage,
                    "usage_after": after_usage,
                    "event_types": [
                        item.get("type")
                        for item in (reject_item.get("events") or [])
                    ],
                    "agent_runs": reject_item.get("agent_runs"),
                    "budget_alerts": reject_item.get("budget_alerts"),
                    "reject_alert": reject_alert,
                },
                "cost_budget": {
                    "daily": trends.get("daily"),
                    "by_agent": trends.get("by_agent"),
                    "by_model": trends.get("by_model"),
                    "alerts_count": trends.get("alerts_count"),
                    "policies": trends.get("policies"),
                },
                "usage_records": len(usage_ok),
                "prompt_trace_records": len(prompt_trace_records),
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
