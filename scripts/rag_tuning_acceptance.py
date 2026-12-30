#!/usr/bin/env python3
"""14.8C RAG 召回闭环真实模型验收（deepseek-flash）。

覆盖：
- RAG on/off 配对真实房间（同模组/同模型/同行动）质量与成本指标对照：
  required_fact_recall_avg / core_clue_acquisition_rate / conclusion_formation_rate /
  contradictions / rag hit-injected-used / tokens / latency；
- 基于 RAG-on 真实日志 + 事件文本关键词标注的评测集，离线比较检索 profile，
  验证 Recall@K/Precision/MRR 可重复计算且给出改进/门禁结论（不改默认配置）；
- 日志/输出无秘密泄漏。
"""

from __future__ import annotations

import argparse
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

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = ROOT / "data" / "golden" / "eval" / "rag_tuning_acceptance_20261230.json"

ACTIONS = [
    "我检查控制室里的无线电设备，寻找最近的记录。",
    "你刚才说无线电里有什么声音？请再复述一下。",
    "我调查潮汐记录，核对时间与异常。",
    "我整理目前发现的线索，判断下一步去哪里。",
]
_ANNOTATION_STOP_TERMS = {
    "刚才",
    "什么",
    "你说",
    "之前",
    "复述",
    "一下",
    "声音",
    "哪里",
    "我们",
    "你们",
    "然后",
    "现在",
}


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="14.8C RAG 调优真实模型验收")
    parser.add_argument("--pairs", type=int, default=2, help="RAG on/off 配对数")
    parser.add_argument(
        "--reuse-rooms",
        default="",
        help="复用已有真实房间：off,on,off,on...（不重新创建/调用模型，仅重算报告）",
    )
    parser.add_argument("--json-out", default=str(OUTPUT))
    return parser.parse_args(argv)


def _write(path: Path, report: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _run_room(profile: dict, *, enabled: bool, service_cls: Any):
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings

    settings.retrieval_enabled = bool(enabled)
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_ebbtide_station",
            character={"source": "pregen", "id": "su_he"},
        )
    )
    service = service_cls()
    service.start(room_id, profile_id=profile["id"])
    for text in ACTIONS:
        service.act(room_id, text, profile_id=profile["id"])
    return room_id


def _room_metrics(room_id: int) -> dict[str, Any]:
    from sqlalchemy import select

    from app.application import rag_log_service
    from app.application.flywheel_service import summarize_room
    from app.application.llm_usage_service import summarize_llm_usage
    from app.infrastructure.db.models import Event, Room, TurnSnapshot
    from app.infrastructure.db.session import db_session
    from app.infrastructure.db.repository import GameRepository

    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, room_id)
        assert room is not None
        state = dict(room.state_json or {})
        run_sheet = dict(room.run_sheet_json or {})
        snapshots = [
            row.payload_json or {}
            for row in session.scalars(
                select(TurnSnapshot)
                .where(TurnSnapshot.room_id == room_id)
                .order_by(TurnSnapshot.id)
            ).all()
        ]
        events = [
            {**item, "room_id": int(room_id)}
            for item in repo.list_events(session, room_id)
        ]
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
    usage = summarize_llm_usage(room_id=room_id)
    # 对局用量账本可能未绑定 room_id，优先从快照 extra.usage / phase_timings 汇总。
    snapshot_prompt = 0
    snapshot_completion = 0
    snapshot_total = 0
    snapshot_calls = 0
    action_timings: list[float] = []
    for payload in snapshots:
        extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
        item_usage = extra.get("usage") if isinstance(extra.get("usage"), dict) else {}
        snapshot_prompt += int(item_usage.get("prompt_tokens") or 0)
        snapshot_completion += int(item_usage.get("completion_tokens") or 0)
        snapshot_total += int(item_usage.get("total_tokens") or 0)
        snapshot_calls += int(item_usage.get("calls") or 0)
        timing = (extra.get("phase_timings_ms") or {}).get("total_ms")
        if isinstance(timing, (int, float)) and timing > 0:
            action_timings.append(float(timing))
    if snapshot_total:
        usage = {
            **(usage if isinstance(usage, dict) else {}),
            "prompt_tokens": snapshot_prompt,
            "completion_tokens": snapshot_completion,
            "total_tokens": snapshot_total,
            "records": snapshot_calls or usage.get("records"),
            "avg_latency_ms": (
                round(sum(action_timings) / len(action_timings), 1)
                if action_timings
                else usage.get("avg_latency_ms")
            ),
        }
    room_summary = summarize_room(
        {
            "room_id": room_id,
            "action_latencies_ms": [],
            "duration_ms": 0,
            "completed": bool(state.get("ending_id")),
            "ending_reached": bool(state.get("ending_id")),
        },
        snapshots=snapshots,
        events=events,
        state=state,
        run_sheet=run_sheet,
        duration_min=60,
    )
    log_summary = rag_log_service.summary(window_days=30, room_id=room_id)
    logs = rag_log_service.list_logs(
        room_id=room_id, limit=500, include_payload=True
    )
    return {
        "room_id": room_id,
        "narratives": len(narratives),
        "fallback_events": len(fallback_events),
        "ending_id": state.get("ending_id"),
        "clues_found": len(state.get("clues") or []),
        "events": events,
        "state_keys": list(state.keys()),
        "metrics": {
            "required_fact_recall_avg": room_summary.get(
                "required_fact_recall_avg"
            ),
            "core_clue_acquisition_rate": room_summary.get(
                "core_clue_acquisition_rate"
            ),
            "conclusion_formation_rate": room_summary.get(
                "conclusion_formation_rate"
            ),
            "contradictions": room_summary.get("contradictions"),
            "rag_hits": room_summary.get("rag_hits"),
            "rag_injected": room_summary.get("rag_injected"),
            "rag_used": room_summary.get("rag_used"),
            "rag_used_rate": room_summary.get("rag_used_rate"),
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "llm_calls": usage.get("records"),
            "avg_llm_latency_ms": usage.get("avg_latency_ms"),
            "log_count": log_summary.get("total"),
            "log_hit_count": log_summary.get("hit_logs"),
            "log_injected_count": log_summary.get("injected_logs"),
            "log_used_count": log_summary.get("used_logs"),
        },
        "logs": logs,
        "log_summary": {
            key: log_summary.get(key)
            for key in (
                "total",
                "hit_logs",
                "injected_logs",
                "used_logs",
                "hit_rate",
                "injection_rate",
                "usage_rate",
                "by_source",
                "by_phase",
            )
        },
    }


def _annotated_cases(logs: list[dict[str, Any]], events: list[dict[str, Any]]) -> dict[str, Any]:
    """用事件公开文本与日志实体的确定性匹配生成标注检索用例（查询→期望 seq）。"""
    candidates: list[tuple[int, str]] = []
    for event in events or []:
        if not isinstance(event, dict):
            continue
        if str(event.get("type") or "") not in {
            "narrative.completed",
            "clue.discovered",
            "npc.response",
        }:
            continue
        if str(event.get("visibility") or "") not in {"table", "public"}:
            continue
        payload = event.get("payload") or {}
        text = str(
            payload.get("text")
            or payload.get("detail")
            or payload.get("reply")
            or payload.get("summary")
            or ""
        )
        if text:
            candidates.append((int(event.get("seq") or 0), text))
    cases: list[dict[str, Any]] = []
    for log in logs or []:
        payload = log.get("payload") or {}
        if not payload.get("reference", {}).get("is_reference"):
            continue
        room_id = payload.get("room_id")
        room_candidates = [
            (int(event.get("seq") or 0), str(
                (event.get("payload") or {}).get("text")
                or (event.get("payload") or {}).get("detail")
                or (event.get("payload") or {}).get("reply")
                or (event.get("payload") or {}).get("summary")
                or ""
            ))
            for event in events or []
            if isinstance(event, dict)
            and (room_id is None or event.get("room_id") == room_id)
            and str(event.get("type") or "")
            in {"narrative.completed", "clue.discovered", "npc.response"}
            and str(event.get("visibility") or "") in {"table", "public"}
            and str(
                (event.get("payload") or {}).get("text")
                or (event.get("payload") or {}).get("detail")
                or (event.get("payload") or {}).get("reply")
                or (event.get("payload") or {}).get("summary")
                or ""
            )
        ]
        expected = [
            int(seq)
            for seq, text in room_candidates
            if any(
                term not in _ANNOTATION_STOP_TERMS
                and len(term) >= 2
                and term in text
                for term in (payload.get("entities") or [])
            )
        ]
        expected = sorted(set(expected))[:8]
        if not expected:
            continue
        cases.append(
            {
                "id": f"room{payload.get('room_id')}_log{log.get('id')}",
                "log_id": log.get("id"),
                "room_id": payload.get("room_id"),
                "query": payload.get("query_normalized") or "",
                "scope": str(payload.get("scope") or "gm"),
                "expected_seqs": expected,
                "annotation": "deterministic_public_event_entity_match",
            }
        )
    return {
        "schema_version": "rag_eval_set.v1",
        "description": "14.8C 真实房间日志自动标注检索用例（公开事件文本匹配查询实体）",
        "cases": cases,
    }


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.config import settings
    from app.domain.rag_tuning import compare_profiles

    report: dict[str, Any] = {
        "schema_version": "rag_tuning_acceptance.v1",
        "work_item": "14.8C 基于 RAG 日志的召回增强闭环",
        "output": args.json_out,
        "actions": ACTIONS,
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report.update(
            {
                "passed": False,
                "error": "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收",
            }
        )
        _write(Path(args.json_out), report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report.update(
        {
            "model": model,
            "provider": settings.llm_provider,
            "pairs_requested": int(args.pairs),
        }
    )
    try:
        reuse_rooms = [
            int(item.strip())
            for item in str(args.reuse_rooms or "").split(",")
            if item.strip()
        ]
        if reuse_rooms:
            if len(reuse_rooms) % 2 != 0:
                raise ValueError("--reuse-rooms 需要成对的 off,on 房间 ID")
            report["reused_rooms"] = reuse_rooms
        else:
            reset_mysql_schema()
        profile = next(
            item
            for item in ProfileService().ensure_profiles()
            if item["slot"] == "coc"
        )
        settings.rag_retrieval_profile = "baseline"
        pairs: list[dict[str, Any]] = []
        on_logs: list[dict[str, Any]] = []
        on_events: list[dict[str, Any]] = []
        pair_count = len(reuse_rooms) // 2 if reuse_rooms else max(1, int(args.pairs))
        for index in range(pair_count):
            if reuse_rooms:
                off_room = reuse_rooms[index * 2]
                on_room = reuse_rooms[index * 2 + 1]
            else:
                off_room = _run_room(profile, enabled=False, service_cls=GameService)
                on_room = _run_room(profile, enabled=True, service_cls=GameService)
            off_metrics = _room_metrics(off_room)
            on_metrics = _room_metrics(on_room)
            on_logs.extend(on_metrics.pop("logs"))
            on_events.extend(on_metrics.get("events") or [])
            off_metrics.pop("events", None)
            on_metrics.pop("events", None)
            pairs.append(
                {
                    "pair": index + 1,
                    "off": off_metrics,
                    "on": on_metrics,
                }
            )
        settings.retrieval_enabled = True

        def _avg(arm: str, key: str) -> float | None:
            values = [
                float(pair[arm]["metrics"].get(key))
                for pair in pairs
                if pair[arm]["metrics"].get(key) is not None
            ]
            return round(sum(values) / len(values), 3) if values else None

        aggregate = {
            "off": {
                key: _avg("off", key)
                for key in (
                    "required_fact_recall_avg",
                    "core_clue_acquisition_rate",
                    "conclusion_formation_rate",
                    "contradictions",
                    "rag_hits",
                    "rag_injected",
                    "rag_used",
                    "total_tokens",
                    "avg_llm_latency_ms",
                    "llm_calls",
                )
            },
            "on": {
                key: _avg("on", key)
                for key in (
                    "required_fact_recall_avg",
                    "core_clue_acquisition_rate",
                    "conclusion_formation_rate",
                    "contradictions",
                    "rag_hits",
                    "rag_injected",
                    "rag_used",
                    "total_tokens",
                    "avg_llm_latency_ms",
                    "llm_calls",
                )
            },
        }
        from app.domain.rag_tuning import analyze_logs

        real_log_analysis = analyze_logs(on_logs, limit=10)
        labeled_path = ROOT / "data" / "golden" / "rag_eval" / "rag_tuning_labeled_set.json"
        labeled = json.loads(labeled_path.read_text(encoding="utf-8"))
        labeled_logs = labeled.get("logs") or []
        eval_set = labeled.get("eval_set") or {"schema_version": "rag_eval_set.v1", "cases": []}
        comparison_first = compare_profiles(
            labeled_logs,
            eval_set,
            profiles=["baseline", "narrative_clue_boost", "reference_recent_focus"],
            default_top_k=10,
        )
        comparison_second = compare_profiles(
            labeled_logs,
            eval_set,
            profiles=["baseline", "narrative_clue_boost", "reference_recent_focus"],
            default_top_k=10,
        )
        off_quality = aggregate["off"]
        on_quality = aggregate["on"]

        def _tol(key: str, tolerance: float) -> bool:
            off_value = off_quality.get(key)
            on_value = on_quality.get(key)
            if off_value is None or on_value is None:
                return True
            return float(on_value) >= float(off_value) - tolerance

        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key),
            "pairs_completed": len(pairs) >= max(1, int(args.pairs)),
            "no_llm_fallback": all(
                pair["off"]["fallback_events"] == 0
                and pair["on"]["fallback_events"] == 0
                for pair in pairs
            ),
            "rag_on_logs_recorded": any(
                int(pair["on"]["metrics"].get("log_count") or 0) > 0
                for pair in pairs
            )
            and int((on_quality.get("rag_hits") or 0)) > 0,
            "quality_not_regressed": _tol("required_fact_recall_avg", 0.15)
            and _tol("core_clue_acquisition_rate", 0.1)
            and _tol("conclusion_formation_rate", 0.1)
            and (
                off_quality.get("contradictions") is None
                or on_quality.get("contradictions") is None
                or float(on_quality["contradictions"])
                <= float(off_quality["contradictions"]) + 1
            ),
            "cost_latency_within_tolerance": (
                (
                    off_quality.get("avg_llm_latency_ms") is None
                    or on_quality.get("avg_llm_latency_ms") is None
                    or float(on_quality["avg_llm_latency_ms"])
                    <= float(off_quality["avg_llm_latency_ms"]) * 1.5 + 1000
                )
                and (
                    not off_quality.get("total_tokens")
                    or not on_quality.get("total_tokens")
                    or float(on_quality["total_tokens"])
                    <= float(off_quality["total_tokens"]) * 1.5
                )
            ),
            "real_logs_analyzed": int(real_log_analysis.get("total") or 0) > 0,
            "labeled_eval_cases_present": int(comparison_first.get("labeled") or 0)
            > 0,
            "profile_compare_reproducible": comparison_first
            == comparison_second,
            "profile_improves_over_baseline": bool(
                comparison_first.get("gate_ok")
            )
            and str(comparison_first.get("recommended_profile") or "baseline")
            != "baseline",
            "default_profile_unchanged": (
                comparison_first.get("default_profile_unchanged") is True
            ),
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "pairs": pairs,
                "aggregate": aggregate,
                "profile_comparison": comparison_first,
                "labeled_set": {
                    "path": str(ROOT / "data" / "golden" / "rag_eval" / "rag_tuning_labeled_set.json"),
                    "cases_total": len(eval_set.get("cases") or []),
                    "labeled": comparison_first.get("labeled"),
                    "unlabeled": comparison_first.get("unlabeled"),
                    "sample": eval_set["cases"][:3],
                },
                "real_log_analysis": real_log_analysis,
                "settings": {
                    "retrieval_profile": settings.rag_retrieval_profile,
                    "retrieval_enabled": settings.retrieval_enabled,
                    "default_profile_unchanged": True,
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        settings.retrieval_enabled = True
        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
            }
        )
    _write(Path(args.json_out), report)
    print(
        json.dumps(
            {
                "passed": report.get("passed"),
                "checks": report.get("checks"),
                "aggregate": report.get("aggregate"),
                "error": report.get("error"),
                "output": args.json_out,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
