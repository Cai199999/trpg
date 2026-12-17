#!/usr/bin/env python3
"""v4 延伸真实验收：分层 LLM 六阶段生成 + 新深度结构（deepseek-flash，新房间）。"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from app.application.context_service import ContextService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_eval_service import room_report
    from app.config import settings
    from app.domain.story_depth import story_depth_report
    from app.domain.story_planning import story_planning_report
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    if not settings.story_pipeline_llm_enabled:
        print("必须设置 STORY_PIPELINE_LLM_ENABLED=true 才能验证分层 LLM 生成")
        return 2
    init_db()
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            # 30 分钟短局默认走确定性 fallback；验收显式选择分层 LLM。
            story_pipeline_llm=True,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    started = time.perf_counter()
    service.start(room_id, profile_id=profile["id"])
    elapsed = round(time.perf_counter() - started, 2)
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        blueprint = copy.deepcopy(sheet.get("blueprint") or {})
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查现场",
            viewer_profile_id=profile["id"],
        )
    trace = blueprint.get("pipeline_trace") or []
    stage_rows = [
        {
            "stage": item.get("stage"),
            "status": item.get("status"),
            "attempts": item.get("attempts"),
            "elapsed_ms": item.get("elapsed_ms"),
            "model": item.get("model"),
            "output_hash": item.get("output_hash"),
        }
        for item in trace
    ]
    before_actions = len(service.get_events(room_id))
    try:
        service.act(
            room_id,
            f"我检查「{sheet['key_nodes'][0]['title']}」现场留下的痕迹，并询问知情者",
            profile_id=profile["id"],
        )
        action_error = ""
    except Exception as exc:
        action_error = str(exc)
    events = service.get_events(room_id)
    narrations = [
        str((e.get("payload") or {}).get("text") or "")
        for e in events
        if e["type"] == "narrative.completed"
    ]
    report = room_report(room_id)
    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "title": sheet.get("title"),
        "story_pipeline_llm_enabled": settings.story_pipeline_llm_enabled,
        "start_elapsed_seconds": elapsed,
        "pipeline_trace": stage_rows,
        "blueprint_status": blueprint.get("status"),
        "blueprint_version": blueprint.get("blueprint_version"),
        "story_depth": story_depth_report(sheet),
        "story_planning": story_planning_report(sheet),
        "story_review": {
            key: (sheet.get("story_review") or {}).get(key)
            for key in (
                "ok",
                "error_count",
                "warning_count",
                "revision_count",
                "llm_review_used",
                "rubric",
                "segmented_quality",
                "core_snapshot_protected",
            )
            if isinstance(sheet.get("story_review"), dict)
        },
        "context_depth": {
            "controlling_idea": (context.get("story_bible") or {}).get("controlling_idea"),
            "dramatic_question": (context.get("story_bible") or {}).get("dramatic_question"),
            "current_scene_goal": (
                ((context.get("world") or {}).get("current_node") or {}).get("scene_card")
                or {}
            ).get("scene_goal"),
            "character_brief_count": len(
                (
                    ((context.get("world") or {}).get("current_node") or {}).get("scene_card")
                    or {}
                ).get("character_briefs")
                or []
            ),
        },
        "action_error": action_error,
        "action_events_added": len(events) - before_actions,
        "narrative_tail": narrations[-1][-260:] if narrations else "",
        "eval_status": report.get("status"),
        "failed_gates": report.get("failed_gates"),
        "required_fact_recall_avg": report.get("observed", {}).get(
            "required_fact_recall_avg"
        ),
        "clue_source_visibility_avg": report.get("observed", {}).get(
            "clue_source_visibility_avg"
        ),
    }
    out_path = ROOT / "data" / "golden" / "eval" / "layered_depth_acceptance_20261216.json"
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
