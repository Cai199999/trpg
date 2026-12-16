#!/usr/bin/env python3
"""v4 Phase D0/D1 真实模型验收：深度结构、场景简报、上下文注入。"""

from __future__ import annotations

import copy
import json
import os
import sys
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
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        first = sheet["key_nodes"][0]
        first_title = first["title"]
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查现场留下的痕迹",
            viewer_profile_id=profile["id"],
        )
    depth_before = story_depth_report(sheet)
    bible = context.get("story_bible") or {}
    current_node = (context.get("world") or {}).get("current_node") or {}
    scene_card = current_node.get("scene_card") or {}
    frame = context.get("scene_keyframe") or {}

    try:
        service.act(
            room_id,
            f"我检查「{first_title}」现场留下的痕迹，并询问知情者的看法",
            profile_id=profile["id"],
        )
    except Exception as exc:
        action_error = str(exc)
    else:
        action_error = ""
    events = service.get_events(room_id)
    narrations = [
        str((e.get("payload") or {}).get("text") or "")
        for e in events
        if e["type"] == "narrative.completed"
    ]
    report = room_report(room_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    out_report = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "title": sheet.get("title"),
        "story_depth": depth_before,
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
        "context_before_action": {
            "controlling_idea": bible.get("controlling_idea"),
            "dramatic_question": bible.get("dramatic_question"),
            "world_facts_count": len(bible.get("world_facts") or []),
            "protagonist_profile": bible.get("protagonist_profile"),
            "current_scene_goal": scene_card.get("scene_goal"),
            "character_brief_count": len(scene_card.get("character_briefs") or []),
            "keyframe_character_briefs": len(frame.get("character_briefs") or []),
        },
        "action_error": action_error,
        "action_count": len(
            {e["payload"].get("turn_id") for e in events if e["type"] == "action.declared"}
        ),
        "narrative_tail": narrations[-1][-300:] if narrations else "",
        "room_report_story_depth": report.get("observed", {}).get("story_depth"),
        "room_report_story_planning": report.get("observed", {}).get("story_planning"),
        "room_report_foreshadowing": report.get("observed", {}).get(
            "foreshadowing_lifecycle"
        ),
        "room_status": state.get("ending_id") or room.status,
    }
    out = ROOT / "data" / "golden" / "eval" / "story_depth_acceptance_20261216.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(out_report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out_report, ensure_ascii=False, indent=2))
    print(f"[saved] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
