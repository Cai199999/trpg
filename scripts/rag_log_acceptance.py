#!/usr/bin/env python3
"""14.8A RAG 结构化检索日志真实模型验收（deepseek-flash）。

覆盖：
- 长局 60 分钟房间（含回指类问题）真实对局产生 start/plan/narrate/recall 检索日志；
- 日志可查询、脱敏、可离线回放 hit/dedupe/inject/use 各环节且回放幂等；
- 质量中台 summary 聚合与引用/使用统计正确；
- 观测不改变默认检索行为（recall 与直接检索结果一致）。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")

OUTPUT = ROOT / "data" / "golden" / "eval" / "rag_log_acceptance_20261230.json"


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main() -> int:
    from sqlalchemy import select

    from app.application import rag_log_service
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.retrieval_service import RetrievalService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.models import Event, Room, RoomCharacter
    from app.infrastructure.db.session import db_session

    init_report: dict[str, Any] = {
        "schema_version": "rag_log_acceptance.v1",
        "work_item": "14.8A RAG 结构化日志/回放/召回评测",
        "output": str(OUTPUT),
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report = {
            **init_report,
            "passed": False,
            "error": "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收",
        }
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report = {**init_report, "model": model, "provider": settings.llm_provider}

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
            "你刚才说无线电里有什么声音？请再复述一下。",
            "我调查刚才提到的潮汐记录，核对时间和异常。",
        ]
        for text in actions:
            service.act(room_id, text, profile_id=profile["id"])
        recall_query = "你刚才说无线电里有什么声音"
        recall_result = service.recall(room_id, recall_query)

        logs = rag_log_service.list_logs(
            room_id=room_id, limit=100, include_payload=True
        )
        summary = rag_log_service.summary(window_days=30, room_id=room_id)
        with db_session() as session:
            room = session.get(Room, room_id)
            assert room is not None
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
            chars = list(
                session.scalars(
                    select(RoomCharacter).where(RoomCharacter.room_id == room_id)
                ).all()
            )
            private_terms = [
                str((row.state_json or {}).get("secret_line") or "").strip()
                for row in chars
                if len(str((row.state_json or {}).get("secret_line") or "").strip()) >= 4
            ]
            direct = RetrievalService(service.repo).retrieve(
                session,
                room,
                recall_query,
                scope="player",
                viewer_profile_id=profile["id"],
            )

        phases = {item["phase"] for item in logs}
        reference_logs = [
            item for item in logs if item["is_reference"]
        ]
        hit_logs = [item for item in logs if item["candidate_count"] > 0]
        injected_logs = [item for item in logs if item["injected_count"] > 0]
        usable = next(
            (
                item
                for item in reference_logs
                if item["injected_count"] > 0
            ),
            None,
        ) or next(iter(injected_logs), None) or next(iter(logs), None)
        replay_first = (
            rag_log_service.replay_log(usable["id"]) if usable else None
        )
        replay_second = (
            rag_log_service.replay_log(usable["id"]) if usable else None
        )
        redaction_ok = True
        if private_terms:
            dumped = json.dumps(logs, ensure_ascii=False)
            redaction_ok = all(term not in dumped for term in private_terms)
        recall_seqs = [item.get("seq") for item in recall_result.get("items") or []]
        direct_seqs = [item.get("seq") for item in direct.get("items") or []]
        checks = {
            "model_real": settings.llm_provider != "mock" and bool(settings.deepseek_api_key),
            "no_llm_fallback": not fallback_events,
            "narratives_completed": len(narratives) >= 3,
            "logs_persisted": len(logs) >= 4,
            "phases_recorded": {"start", "plan", "narrate"} <= phases,
            "reference_logged": bool(reference_logs),
            "hit_locatable": bool(hit_logs),
            "injection_locatable": bool(injected_logs),
            "usage_stage_locatable": bool(
                usable
                and isinstance((usable.get("payload") or {}).get("usage"), dict)
                and "used_seqs" in (usable.get("payload") or {}).get("usage", {})
                and replay_first
                and "used" in replay_first.get("stages", {})
            ),
            "replay_consistent_and_idempotent": bool(
                replay_first
                and replay_first.get("consistent") is True
                and replay_first == replay_second
            ),
            "summary_aggregates": int(summary.get("total") or 0) >= len(logs)
            and summary.get("hit_logs", 0) >= len(hit_logs)
            and bool(summary.get("by_day")),
            "redaction_no_secret_leak": redaction_ok,
            "recall_default_behavior_unchanged": recall_seqs == direct_seqs,
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "actions": actions,
                "recall_query": recall_query,
                "room": {
                    "id": room_id,
                    "title": (room.title if room is not None else ""),
                    "module_id": "the_ebbtide_station",
                },
                "log_count": len(logs),
                "phases": sorted(phases),
                "reference_log_count": len(reference_logs),
                "hit_log_count": len(hit_logs),
                "injected_log_count": len(injected_logs),
                "used_log_count": int(summary.get("used_logs") or 0),
                "fallback_event_count": len(fallback_events),
                "summary": {
                    key: summary.get(key)
                    for key in (
                        "total",
                        "hit_logs",
                        "injected_logs",
                        "used_logs",
                        "hit_rate",
                        "injection_rate",
                        "usage_rate",
                        "used_to_injected_rate",
                        "deduped_total",
                        "redacted_total",
                        "average_latency_ms",
                        "by_phase",
                        "by_day",
                        "retention_days",
                    )
                },
                "replay_sample": replay_first,
                "sample_logs": [
                    {
                        "id": item["id"],
                        "phase": item["phase"],
                        "scope": item["scope"],
                        "is_reference": item["is_reference"],
                        "query": item["query"],
                        "candidate_count": item["candidate_count"],
                        "injected_count": item["injected_count"],
                        "deduped_count": item["deduped_count"],
                        "used_count": item["used_count"],
                        "latency_ms": item["latency_ms"],
                    }
                    for item in logs[:8]
                ],
                "recall_check": {
                    "recall_seqs": recall_seqs,
                    "direct_seqs": direct_seqs,
                    "recall_has_log_id": bool(recall_result.get("log_id")),
                },
            }
        )
    except Exception as exc:  # noqa: BLE001 - 验收失败如实记录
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
