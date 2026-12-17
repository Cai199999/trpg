#!/usr/bin/env python3
"""P2 真实模型验收：LLM 评审闭环、阶段缓存、异步预生成与默认策略。"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _wait_prefetch(room_id: int, timeout: float = 420.0) -> dict:
    from app.application.story_prefetch_service import StoryPrefetchService

    deadline = time.time() + timeout
    while time.time() < deadline:
        status = StoryPrefetchService.status(room_id)
        if status.get("status") in {"done", "failed", "none"}:
            return status
        time.sleep(0.5)
    return StoryPrefetchService.status(room_id)


def _pipeline_summary(sheet: dict) -> dict:
    blueprint = sheet.get("blueprint") if isinstance(sheet.get("blueprint"), dict) else {}
    trace = [
        item for item in (blueprint.get("pipeline_trace") or []) if isinstance(item, dict)
    ]
    return {
        "blueprint_status": blueprint.get("status"),
        "blueprint_version": blueprint.get("blueprint_version"),
        "stage_elapsed_ms_total": round(
            sum(float(item.get("elapsed_ms") or 0) for item in trace), 1
        ),
        "cache_hits": sum(1 for item in trace if item.get("cache_hit")),
        "stage_count": len(trace),
        "trace": [
            {
                "stage": item.get("stage"),
                "status": item.get("status"),
                "attempts": item.get("attempts"),
                "cache_hit": bool(item.get("cache_hit")),
                "elapsed_ms": item.get("elapsed_ms"),
                "llm_fields": item.get("llm_fields"),
            }
            for item in trace
        ],
    }


def main() -> int:
    from app.application.flywheel_service import experiment_metadata
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_prefetch_service import StoryPrefetchService
    from app.application.story_review_service import StoryReviewService
    from app.config import settings
    from app.domain.story_depth import story_depth_report
    from app.domain.story_planning import story_planning_report
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    if not settings.story_pipeline_llm_enabled:
        print("必须设置 STORY_PIPELINE_LLM_ENABLED=true")
        return 2
    init_db()
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )

    common = dict(
        profile_id=profile["id"],
        ruleset_id="custom_d100",
        content_pack_id="custom_lighthouse",
        story_source="generated",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
        character={"source": "pregen", "id": "reporter"},
    )
    service = GameService()
    short_room = RoomService().create_room(
        RoomCreateSpec(**common, time_target_min=30)
    )
    short_policy = service.maybe_prefetch_generated_story(short_room)
    StoryPrefetchService.clear(short_room)

    room_id = RoomService().create_room(RoomCreateSpec(**common, time_target_min=60))
    scheduled = service.maybe_prefetch_generated_story(room_id)
    prefetch_status = _wait_prefetch(room_id)
    started = time.perf_counter()
    service.start(room_id, profile_id=profile["id"])
    first_start_elapsed = round(time.perf_counter() - started, 2)
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
    events = service.get_events(room_id)
    finalized = [event for event in events if event["type"] == "story.finalized"][-1]

    revised = StoryReviewService().review_and_revise_story(
        copy.deepcopy(sheet), use_llm=True, max_revisions=1
    )
    review = revised.get("story_review") or {}
    llm_review = {
        "enabled_setting": bool(settings.story_review_llm_enabled),
        "use_llm_arg": True,
        "used": review.get("llm_review_used"),
        "llm_revision_used": review.get("llm_revision_used"),
        "status": review.get("llm_review_status"),
        "model": review.get("llm_review_model"),
        "max_tokens": settings.story_review_llm_max_tokens,
        "llm_issues": [
            {
                "code": item.get("code"),
                "severity": item.get("severity"),
                "detail": str(item.get("detail") or "")[:180],
            }
            for item in review.get("llm_issues") or []
        ],
        "initial_llm_issues": [
            {
                "code": item.get("code"),
                "severity": item.get("severity"),
                "detail": str(item.get("detail") or "")[:180],
            }
            for item in review.get("initial_llm_issues") or []
        ],
        "revision_count": review.get("revision_count"),
        "revision_diff": review.get("revision_diff"),
        "core_snapshot_protected": review.get("core_snapshot_protected"),
        "ok": review.get("ok"),
    }

    # 新房间 2：相同请求签名，验证阶段缓存复用（开局只等未完成阶段/直接命中缓存）。
    room2 = RoomService().create_room(RoomCreateSpec(**common, time_target_min=60))
    started2 = time.perf_counter()
    service.start(room2, profile_id=profile["id"])
    second_start_elapsed = round(time.perf_counter() - started2, 2)
    with db_session() as session:
        room_row = session.get(Room, room2)
        sheet2 = copy.deepcopy(room_row.run_sheet_json or {})
    events2 = service.get_events(room2)
    finalized2 = [event for event in events2 if event["type"] == "story.finalized"][-1]

    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "cache_path": settings.story_pipeline_cache_path,
        "experiment": experiment_metadata(
            tier="story_60", samples=2, baseline_path=""
        ),
        "default_policy": {
            "short_room_duration_min": 30,
            "short_room_prefetch": short_policy,
            "long_room_duration_min": 60,
            "long_room_prefetch": scheduled,
        },
        "prefetch": {
            "room_id": room_id,
            "status": prefetch_status,
            "finalize_payload": {
                "prefetch_hit": finalized["payload"].get("prefetch_hit"),
                "prefetch_status": finalized["payload"].get("prefetch_status"),
            },
            "start_elapsed_seconds": first_start_elapsed,
        },
        "first_room": {
            "room_id": room_id,
            "title": sheet.get("title"),
            "story_depth": story_depth_report(sheet),
            "story_planning": story_planning_report(sheet),
            "deterministic_review": {
                "ok": (sheet.get("story_review") or {}).get("ok"),
                "error_count": (sheet.get("story_review") or {}).get("error_count"),
                "warning_count": (sheet.get("story_review") or {}).get("warning_count"),
            },
            "pipeline": _pipeline_summary(sheet),
        },
        "llm_review_closure": llm_review,
        "second_room": {
            "room_id": room2,
            "title": sheet2.get("title"),
            "start_elapsed_seconds": second_start_elapsed,
            "deterministic_review": {
                "ok": (sheet2.get("story_review") or {}).get("ok"),
                "error_count": (sheet2.get("story_review") or {}).get("error_count"),
                "warning_count": (sheet2.get("story_review") or {}).get("warning_count"),
            },
            "finalize_prefetch": {
                "prefetch_hit": finalized2["payload"].get("prefetch_hit"),
                "prefetch_status": finalized2["payload"].get("prefetch_status"),
            },
            "pipeline": _pipeline_summary(sheet2),
            "story_depth_ok": (
                story_depth_report(sheet2).get("event_graph_orphans") == 0
                and story_planning_report(sheet2).get("consistency_ok") is True
            ),
        },
    }
    out_path = (
        ROOT / "data" / "golden" / "eval" / "p2_evolution_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    if not review.get("llm_review_used"):
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
