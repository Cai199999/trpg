#!/usr/bin/env python3
"""真实模型新房间生成 + 短对局冒烟验收（deepseek-flash，不使用 mock）。"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEMPLATES = (
    "我检查「{title}」现场留下的痕迹，仔细搜索线索",
    "我观察「{title}」的环境细节，并向知情者询问情况",
    "我沿着「{title}」留下的线索继续追查，核对物证",
    "我搜查「{title}」附近，检查门窗、地面和可用物品",
    "我整理「{title}」里已经发现的事实，寻找矛盾之处",
)


def main() -> int:
    from app.application.context_service import ContextService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_eval_service import room_report
    from app.config import settings
    from app.domain.story_depth import story_depth_report
    from app.domain.story_graph import available_ending_choices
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
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查现场",
            viewer_profile_id=profile["id"],
        )
    rows: list[dict] = []
    for index in range(10):
        with db_session() as session:
            room = session.get(Room, room_id)
            state = dict(room.state_json or {})
            if room.status == "ended" or state.get("ending_id"):
                break
            sheet_now = dict(room.run_sheet_json or {})
            node_id = str(state.get("current_node_id") or "")
            node = next(
                (item for item in sheet_now.get("key_nodes", []) if item.get("id") == node_id),
                {},
            )
            node_title = str(node.get("title") or node_id)
            available = available_ending_choices(sheet_now, state)
            ending_by_choice = {
                str(ending.get("choice")): ending
                for ending in (sheet_now.get("endings") or [])
                if isinstance(ending, dict) and ending.get("choice")
            }
            ending_choices = [
                ending_by_choice[str(item.get("choice"))]
                for item in available
                if str(item.get("choice")) in ending_by_choice
            ]
        choice = None
        if not node.get("links") and ending_choices:
            ce = ending_choices[0]
            choice = str(ce.get("choice"))
            action = f"我面对「{node_title}」做出选择：{ce.get('choice_label') or ce.get('title')}"
        else:
            action = TEMPLATES[index % len(TEMPLATES)].format(title=node_title)
        try:
            service.act(room_id, action, profile_id=profile["id"], choice=choice)
            error = ""
        except Exception as exc:
            error = str(exc)
        events = service.get_events(room_id)
        narrations = [
            str((e.get("payload") or {}).get("text") or "")
            for e in events
            if e["type"] == "narrative.completed"
        ]
        with db_session() as session:
            room = session.get(Room, room_id)
            state = dict(room.state_json or {})
        rows.append(
            {
                "turn": index + 1,
                "node_before": node_id,
                "node_title": node_title,
                "action": action,
                "choice": choice,
                "error": error,
                "node_after": state.get("current_node_id"),
                "ending_id": state.get("ending_id"),
                "clues": len(state.get("clues") or []),
                "narrative_tail": narrations[-1][-240:] if narrations else "",
            }
        )
        if error or state.get("ending_id") or room.status == "ended":
            break
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        final_sheet = dict(room.run_sheet_json or {})
        report = room_report(room_id)
        status = room.status
    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "title": sheet.get("title"),
        "story_depth": story_depth_report(sheet),
        "story_planning": story_planning_report(sheet),
        "story_review": {
            key: (sheet.get("story_review") or {}).get(key)
            for key in ("ok", "error_count", "warning_count", "revision_count", "llm_review_used")
        },
        "context_depth": {
            "controlling_idea": (context.get("story_bible") or {}).get("controlling_idea"),
            "dramatic_question": (context.get("story_bible") or {}).get("dramatic_question"),
            "character_brief_count": len(
                (
                    ((context.get("world") or {}).get("current_node") or {}).get("scene_card")
                    or {}
                ).get("character_briefs")
                or []
            ),
        },
        "actions": len(rows),
        "room_status": status,
        "ending_id": state.get("ending_id"),
        "ending_title": state.get("ending_title"),
        "resolved_nodes": state.get("resolved_nodes") or [],
        "clues": state.get("clues") or [],
        "narrative_depth": report.get("observed", {}).get("narrative_depth"),
        "story_planning_final": report.get("observed", {}).get("story_planning"),
        "foreshadowing_lifecycle": report.get("observed", {}).get("foreshadowing_lifecycle"),
        "required_fact_recall_avg": report.get("observed", {}).get("required_fact_recall_avg"),
        "clue_source_visibility_avg": report.get("observed", {}).get("clue_source_visibility_avg"),
        "eval_status": report.get("status"),
        "failed_gates": report.get("failed_gates"),
        "action_log": rows,
    }
    path = ROOT / "data" / "golden" / "eval" / "generation_smoke_acceptance_20261216.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("room_id", "title", "actions", "room_status", "ending_id", "ending_title", "resolved_nodes", "clues", "eval_status", "failed_gates", "required_fact_recall_avg", "clue_source_visibility_avg")}, ensure_ascii=False, indent=2))
    print("[turns]")
    for row in rows:
        print(f"T{row['turn']} {row['node_before']}->{row['node_after']} clues={row['clues']} ending={row['ending_id']} err={row['error']!r}")
        print("  ", row["narrative_tail"][-160:].replace("\n", " "))
    print(f"[saved] {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
