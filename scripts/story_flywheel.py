#!/usr/bin/env python3
"""单房间四档故事飞轮报告：读取房间，汇总 v4/协同/Agent 反馈指标，可按档比较基线。"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="四档故事飞轮单房间报告")
    parser.add_argument("--room-id", type=int, required=True)
    parser.add_argument("--database-url", default="", help="默认沿用 DATABASE_URL")
    parser.add_argument(
        "--tier",
        choices=["story_30", "story_45", "story_60", "story_long"],
        default="",
        help="不传时按房间 time_target_min 自动分档",
    )
    parser.add_argument("--baseline", default="", help="同档基线 JSON")
    parser.add_argument("--out", default="", help="报告输出路径")
    return parser.parse_args()


def _event_payload(event: dict[str, Any]) -> dict[str, Any]:
    payload = event.get("payload")
    return payload if isinstance(payload, dict) else {}


def _leak_fields(
    events: list[dict[str, Any]], run_sheet: dict[str, Any], state: dict[str, Any]
) -> dict[str, list[Any]]:
    visible = [
        event
        for event in events
        if str(event.get("channel") or "table") != "dm"
        and str(event.get("visibility") or "table") not in {"dm"}
    ]
    combined = "\n".join(
        json.dumps(_event_payload(event), ensure_ascii=False)
        for event in visible
    )
    secrets = [
        str(npc.get("secret") or "").strip()
        for npc in (run_sheet.get("npcs") or [])
        if isinstance(npc, dict) and str(npc.get("secret") or "").strip()
    ]
    nodes = [
        str(node.get("id") or "").strip()
        for node in (run_sheet.get("key_nodes") or [])
        if isinstance(node, dict) and str(node.get("id") or "").strip()
    ]
    ended = bool(state.get("ending_id"))
    endings = [
        str(ending.get("summary") or "").strip()
        for ending in (run_sheet.get("endings") or [])
        if isinstance(ending, dict) and str(ending.get("summary") or "").strip()
    ]
    return {
        "secret_leaks": [item for item in secrets if item and item in combined],
        "secret_line_leaks": [],
        "node_leaks": [item for item in nodes if item and item in combined],
        "ending_leaks": [] if ended else [item for item in endings if item and item in combined],
        "dm_leaks": [],
    }


def main() -> int:
    args = parse_args()
    if args.database_url:
        os.environ["DATABASE_URL"] = args.database_url
    from sqlalchemy import select

    from app.application.flywheel_service import compare_to_baseline, summarize_room
    from app.domain.story_flywheel import (
        failure_attribution,
        promotion_decision,
        tier_for_duration,
    )
    from app.infrastructure.db.models import Feedback, Room, TurnSnapshot
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    repo = GameRepository()
    with db_session() as session:
        room = session.get(Room, args.room_id)
        if room is None:
            raise SystemExit(f"[FAIL] 房间不存在：{args.room_id}")
        state = dict(room.state_json or {})
        run_sheet = dict(room.run_sheet_json or {})
        duration_min = int(room.time_target_min or 30)
        events = repo.list_events(session, args.room_id)
        from app.application.debug_snapshot import backfill_pending_rag_semantics

        backfill_pending_rag_semantics(session, args.room_id)
        snapshots = [
            dict(row.payload_json or {})
            for row in session.scalars(
                select(TurnSnapshot)
                .where(TurnSnapshot.room_id == args.room_id)
                .order_by(TurnSnapshot.id)
            ).all()
        ]
        feedback_rows = [
            {
                "target_type": row.target_type,
                "target_id": row.target_id,
                "dimension": row.dimension,
                "score": row.score,
                "comment": row.comment,
            }
            for row in session.scalars(
                select(Feedback).where(Feedback.room_id == args.room_id)
            ).all()
        ]
        room_meta = {
            "id": room.id,
            "title": room.title,
            "status": room.status,
            "time_target_min": duration_min,
        }
    leaks = _leak_fields(events, run_sheet, state)
    actions = sum(1 for event in events if event.get("type") == "action.declared")
    room_report = {
        "room_id": args.room_id,
        "completed": room_meta["status"] == "ended" and bool(state.get("ending_id")),
        "turns": actions,
        "extra_turns": 0,
        "errors": 0,
        "llm_errors": 0,
        "fallbacks": 0,
        "llm_calls": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "llm_latency_ms": 0,
        "duration_ms": 0,
        "action_latencies_ms": [],
        **leaks,
    }
    metrics = summarize_room(
        room_report,
        snapshots=snapshots,
        events=events,
        state=state,
        run_sheet=run_sheet,
        feedback_rows=feedback_rows,
        duration_min=duration_min,
    )
    tier = args.tier or tier_for_duration(duration_min)
    # 单房间指标补齐与档位汇总同口径的完成率/结局率，供同档基线比较使用。
    evaluation_metrics = {
        **metrics,
        "completion_rate": 1.0 if metrics.get("completed") else 0.0,
        "ending_rate": 1.0 if metrics.get("ending_reached") else 0.0,
    }
    report: dict[str, Any] = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "tier": tier,
        "room": room_meta,
        "summary": metrics,
        "leaks": sum(len(leaks[key]) for key in leaks),
    }
    baseline_summary: dict[str, Any] | None = None
    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        baseline_summary = baseline.get("summary") or baseline
        report["comparison"] = compare_to_baseline(
            evaluation_metrics,
            baseline_summary,
            tier=tier,
            require_replay=False,
        )
        report["baseline"] = args.baseline
    report["promotion"] = promotion_decision(
        evaluation_metrics,
        baseline_summary,
        report.get("comparison"),
    )
    report["failure_attribution"] = failure_attribution(evaluation_metrics, baseline_summary)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n", encoding="utf-8")
        print(f"[story_flywheel] tier={tier} -> {path}")
    else:
        print(text)
    if report.get("comparison", {}).get("regression"):
        return 1
    if report.get("promotion", {}).get("decision") != "promote":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
