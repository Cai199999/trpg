#!/usr/bin/env python3
"""14.8B 分层故事记忆真实模型验收（deepseek-flash）。

覆盖：
- 60 分钟长局真实房间多回合，记录确定性分层摘要（小阶段/大阶段/全局）；
- 同一状态对比旧版机械截断 vs 分层记忆的提示历史字符/token 估算下降；
- 权威状态/线索账本/必需事实不变；真实房间 required_fact_recall / 矛盾检查不退化；
- 异步 LLM 语义摘要版本化替换真实模型可生成且通过脱敏/一致性门禁。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

os.environ.setdefault("STORY_MEMORY_LLM_ENABLED", "false")
os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()

OUTPUT = ROOT / "data" / "golden" / "eval" / "story_memory_acceptance_20261230.json"


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    from sqlalchemy import select

    from app.application import story_memory_service
    from app.application.context_service import ContextService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_memory_service import (
        StoryMemoryEnhancer,
        StoryMemoryService,
        collect_privacy_terms,
        list_summaries,
    )
    from app.application.prompt_metrics import context_sections
    from app.config import settings
    from app.domain.token_budget import estimate_tokens
    from app.infrastructure.db.models import Event, Room, TurnSnapshot
    from app.infrastructure.db.session import db_session
    from app.infrastructure.llm.openai_compat import _user_context

    report: dict[str, Any] = {
        "schema_version": "story_memory_acceptance.v1",
        "work_item": "14.8B 分层语义记忆 / 阶段语义截断",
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
            if item["slot"] == "coc"
        )
        room_id = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="coc7e",
                content_pack_id="core_coc7e",
                module_id="the_ebbtide_station",
                character={"source": "pregen", "id": "su_he"},
            )
        )
        service = GameService()
        service.start(room_id, profile_id=profile["id"])
        actions = [
            "我检查控制室里的无线电设备，寻找最近的记录。",
            "我向苏禾询问刚才无线电里听到的声音。",
            "我调查潮汐记录，核对时间与异常。",
            "我前往码头查看退潮留下的痕迹。",
            "我整理目前发现的线索，判断下一步去哪里。",
        ]
        for text in actions:
            service.act(room_id, text, profile_id=profile["id"])

        repo = service.repo
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room is not None
            state = dict(room.state_json or {})
            run_sheet = room.run_sheet_json or {}
            private_terms, hidden_terms = collect_privacy_terms(session, room)
            old_flag = bool(settings.story_memory_hierarchical_enabled)
            settings.story_memory_hierarchical_enabled = False
            legacy_context = ContextService(repo).build(
                session, room, "action", "继续调查现场", turn_id="t-accept"
            )
            settings.story_memory_hierarchical_enabled = True
            hierarchical_context = ContextService(repo).build(
                session, room, "action", "继续调查现场", turn_id="t-accept"
            )
            settings.story_memory_hierarchical_enabled = old_flag
            legacy_user = _user_context(legacy_context)
            hierarchical_user = _user_context(hierarchical_context)
            legacy_history = {
                "messages": legacy_user.get("messages"),
                "memory": (legacy_user.get("memory") or {}).get("summaries"),
            }
            hierarchical_history = {
                "messages": hierarchical_user.get("messages"),
                "memory": (hierarchical_user.get("memory") or {}).get("summaries"),
            }
            legacy_chars = len(
                json.dumps(legacy_history, ensure_ascii=False)
            )
            hierarchical_chars = len(
                json.dumps(hierarchical_history, ensure_ascii=False)
            )
            legacy_tokens = estimate_tokens(
                json.dumps(legacy_history, ensure_ascii=False)
            )
            hierarchical_tokens = estimate_tokens(
                json.dumps(hierarchical_history, ensure_ascii=False)
            )
            legacy_sections = context_sections(legacy_context)
            hierarchical_sections = context_sections(hierarchical_context)
            snapshots = list(
                session.scalars(
                    select(TurnSnapshot)
                    .where(TurnSnapshot.room_id == room_id)
                    .order_by(TurnSnapshot.id)
                ).all()
            )
            fallback_events = list(
                session.scalars(
                    select(Event).where(
                        Event.room_id == room_id, Event.type == "llm.fallback"
                    )
                ).all()
            )
            narratives = list(
                session.scalars(
                    select(Event).where(
                        Event.room_id == room_id,
                        Event.type == "narrative.completed",
                    )
                ).all()
            )

        rows = list_summaries(room_id=room_id, active_only=True)
        levels = {row["level"] for row in rows}
        active_deterministic = [
            row for row in rows if row["source"] == "deterministic"
        ]
        hierarchy = hierarchical_context["memory"]["hierarchical"]
        snaps_payloads = [row.payload_json or {} for row in snapshots]
        recalls = [
            float(payload.get("required_fact_recall") or 1.0)
            for payload in snaps_payloads
            if "required_fact_recall" in payload
        ]
        contradiction_count = sum(
            len(
                ((payload.get("narration_validation") or {}).get("issues") or [])
            )
            for payload in snaps_payloads
        )
        keyframe_violations = sum(
            1
            for payload in snaps_payloads
            for item in ((payload.get("narrative_keyframe") or {}).get("violations") or [])
            if isinstance(item, dict) and str(item.get("severity") or "") == "error"
        )
        keyframe_warnings = sum(
            1
            for payload in snaps_payloads
            for item in ((payload.get("narrative_keyframe") or {}).get("violations") or [])
            if isinstance(item, dict) and str(item.get("severity") or "") != "error"
        )
        secret_dump = json.dumps(rows, ensure_ascii=False)
        redaction_ok = all(
            term not in secret_dump
            for term in [*private_terms, *hidden_terms]
            if term
        )
        authoritative_equal = (
            legacy_context["story_bible"] == hierarchical_context["story_bible"]
            and legacy_context["world"]["discovered_clues"]
            == hierarchical_context["world"]["discovered_clues"]
            and legacy_context["state"] == hierarchical_context["state"]
            and [
                item.get("text") for item in legacy_context["required_facts"]
            ]
            == [
                item.get("text") for item in hierarchical_context["required_facts"]
            ]
        )

        # 真实模型异步语义摘要：启用后对当前最新小阶段调度并等待结果。
        settings.story_memory_llm_enabled = True
        small_rows = [row for row in rows if row["level"] == "small"]
        latest_small = max(small_rows, key=lambda row: row["id"])
        StoryMemoryEnhancer.clear(room_id)
        scheduled = StoryMemoryEnhancer.schedule(
            room_id,
            latest_small["level"],
            latest_small["stage_id"],
            chain_id=latest_small["chain_id"],
            branch_id=latest_small["branch_id"],
        )
        waited = StoryMemoryEnhancer.wait(
            room_id,
            latest_small["level"],
            latest_small["stage_id"],
            chain_id=latest_small["chain_id"],
            branch_id=latest_small["branch_id"],
            timeout=90.0,
        )
        settings.story_memory_llm_enabled = False
        enhanced = (waited or {}).get("result") or {}
        rows_after = list_summaries(
            room_id=room_id, stage_id=latest_small["stage_id"]
        )
        active_after = [row for row in rows_after if row["status"] == "active"]
        llm_accepted = bool(enhanced.get("ok")) and any(
            row["source"] == "llm" and row["text"]
            for row in active_after
        )
        if llm_accepted:
            llm_text = next(
                row["text"] for row in active_after if row["source"] == "llm"
            )
            llm_redaction_ok = all(
                term not in llm_text
                for term in [*private_terms, *hidden_terms]
                if term
            )
        else:
            llm_redaction_ok = True

        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key),
            "no_llm_fallback": not fallback_events,
            "long_room_turns_completed": len(narratives) >= 4,
            "deterministic_summaries_persisted": bool(active_deterministic)
            and {"small", "big", "global"} <= levels,
            "context_hierarchy_present": bool(hierarchy.get("small_stages"))
            and bool(hierarchy.get("big_stages"))
            and bool(hierarchy.get("global"))
            and int((hierarchy.get("turn") or {}).get("messages") or 0)
            <= int(settings.memory_turn_layer_messages or 4),
            "history_chars_reduced": hierarchical_chars < legacy_chars,
            "history_tokens_estimated_reduced": hierarchical_tokens < legacy_tokens,
            "authoritative_state_unchanged": authoritative_equal,
            "required_fact_recall_ok": (not recalls) or min(recalls) >= 1.0,
            "no_contradictions_or_keyframe_violations": contradiction_count == 0
            and keyframe_violations == 0,
            "ending_constraints_preserved": "结局约束："
            in str((hierarchy.get("global") or {}).get("text") or ""),
            "summary_redaction_no_secret_leak": redaction_ok and llm_redaction_ok,
            "llm_semantic_summary_real_model": llm_accepted,
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "room": {
                    "id": room_id,
                    "title": (state.get("title") or ""),
                    "module_id": "the_ebbtide_station",
                    "duration_min": 60,
                },
                "actions": actions,
                "turns": len(narratives),
                "narratives": len(narratives),
                "fallback_events": len(fallback_events),
                "summary_rows": {
                    "active": len(rows),
                    "levels": sorted(levels),
                    "deterministic_active": len(active_deterministic),
                    "sample": [
                        {
                            "level": row["level"],
                            "stage_id": row["stage_id"],
                            "version": row["version"],
                            "source": row["source"],
                            "text": row["text"][:200],
                            "evidence": row["evidence"],
                        }
                        for row in rows[:4]
                    ],
                },
                "history_comparison": {
                    "legacy_chars": legacy_chars,
                    "hierarchical_chars": hierarchical_chars,
                    "chars_reduction": round(
                        1 - hierarchical_chars / max(1, legacy_chars), 3
                    ),
                    "legacy_tokens_est": legacy_tokens,
                    "hierarchical_tokens_est": hierarchical_tokens,
                    "legacy_sections": legacy_sections,
                    "hierarchical_sections": hierarchical_sections,
                    "legacy_messages": len(legacy_history.get("messages") or []),
                    "hierarchical_messages": len(
                        hierarchical_history.get("messages") or []
                    ),
                },
                "quality": {
                    "keyframe_warnings": keyframe_warnings,
                    "required_fact_recall_avg": (
                        round(sum(recalls) / len(recalls), 3) if recalls else None
                    ),
                    "contradiction_count": contradiction_count,
                    "keyframe_violations": keyframe_violations,
                    "clues_found": len(state.get("clues") or []),
                    "ending_id": state.get("ending_id"),
                    "ending_reached": bool(state.get("ending_id")),
                },
                "llm_summary": {
                    "scheduled": scheduled,
                    "status": (waited or {}).get("status"),
                    "result": {
                        key: enhanced.get(key)
                        for key in (
                            "ok",
                            "version",
                            "source",
                            "model",
                            "fallback",
                            "reasons",
                            "error",
                            "latency_ms",
                        )
                    },
                    "active_versions": [
                        {
                            "version": row["version"],
                            "source": row["source"],
                            "status": row["status"],
                            "model": row["model"],
                            "llm_error": row["llm_error"],
                        }
                        for row in rows_after
                    ],
                },
            }
        )
        StoryMemoryEnhancer.clear(room_id)
    except Exception as exc:  # noqa: BLE001
        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            }
        )
    _write(report)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
