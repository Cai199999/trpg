#!/usr/bin/env python3
"""v4 D5：45 分钟长局新房间真实模型验收（deepseek-flash）。"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TEMPLATES = (
    "我检查「{title}」现场留下的痕迹，仔细搜索可能被遗漏的线索",
    "我勘查「{title}」周围，翻找纸页、物件和异常痕迹",
    "我观察「{title}」的环境细节，并向在场的人询问刚才发生的事",
    "我沿着「{title}」的线索继续追查，核对时间线与物证",
    "我搜查「{title}」附近，检查门窗、地面和可用的物品",
    "我围绕「{title}」整理已发现的线索，寻找互相矛盾的地方",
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
    from app.domain.story_foreshadow import foreshadow_context_summary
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
            time_target_min=45,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须在封城前查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        depth_before = story_depth_report(sheet)
        planning_before = story_planning_report(sheet)
        review_before = {
            key: (sheet.get("story_review") or {}).get(key)
            for key in ("ok", "error_count", "warning_count", "revision_count")
        }
        title = str(sheet.get("title") or "")

    action_rows: list[dict] = []
    ending_reached = False
    for index in range(20):
        with db_session() as session:
            room = session.get(Room, room_id)
            state = dict(room.state_json or {})
            if room.status == "ended" or state.get("ending_id"):
                ending_reached = True
                break
            sheet_now = dict(room.run_sheet_json or {})
            node_id = str(state.get("current_node_id") or "")
            node = next(
                (
                    item
                    for item in sheet_now.get("key_nodes", [])
                    if item.get("id") == node_id
                ),
                {},
            )
            node_title = str(node.get("title") or node_id)
            # 只选当前状态真正可用的终局路线，避免在未满足条件的路线上反复等待。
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
        if not node.get("links") and ending_choices:
            # 终局：选一个明确路线，触发真实收束。
            choice_ending = ending_choices[0]
            choice = str(choice_ending.get("choice"))
            action = f"我面对「{node_title}」做出选择：{choice_ending.get('choice_label') or choice_ending.get('title')}"
        else:
            action = TEMPLATES[index % len(TEMPLATES)].format(title=node_title)
            choice = None
        try:
            service.act(
                room_id,
                action,
                profile_id=profile["id"],
                choice=choice,
            )
            error = ""
        except Exception as exc:
            error = str(exc)
        events = service.get_events(room_id)
        last_action_events = []
        for event in reversed(events):
            if event["type"] == "action.declared" and event["payload"].get("text") == action:
                last_action_events.append(event)
                break
        narrations = [
            str((e.get("payload") or {}).get("text") or "")
            for e in events
            if e["type"] == "narrative.completed"
        ]
        with db_session() as session:
            room = session.get(Room, room_id)
            state = dict(room.state_json or {})
        action_rows.append(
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
                "clock_min": state.get("clock_min"),
                "narrative_tail": narrations[-1][-240:] if narrations else "",
            }
        )
        if error:
            break
        if state.get("ending_id") or room.status == "ended":
            ending_reached = True
            break

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        sheet_final = dict(room.run_sheet_json or {})
        room_status = room.status
        report = room_report(room_id)
        context_open = foreshadow_context_summary(
            sheet_final, state
        )
    report_data = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "title": title,
        "duration_target_min": 45,
        "actions": len(action_rows),
        "ending_reached": ending_reached,
        "room_status": room_status,
        "ending_id": state.get("ending_id"),
        "ending_title": state.get("ending_title"),
        "ending_kind": state.get("ending_kind"),
        "clue_count": len(state.get("clues") or []),
        "resolved_nodes": state.get("resolved_nodes") or [],
        "story_depth_before": depth_before,
        "story_planning_before": planning_before,
        "story_review_before": review_before,
        "story_depth_final": story_depth_report(sheet_final),
        "foreshadowing_lifecycle": report.get("observed", {}).get(
            "foreshadowing_lifecycle"
        ),
        "open_foreshadowing": context_open,
        "eval_status": report.get("status"),
        "failed_gates": report.get("failed_gates"),
        "required_fact_recall_avg": report.get("observed", {}).get(
            "required_fact_recall_avg"
        ),
        "clue_source_visibility_avg": report.get("observed", {}).get(
            "clue_source_visibility_avg"
        ),
        "action_log": action_rows,
    }
    out = (
        ROOT
        / "data"
        / "golden"
        / "eval"
        / "story_longform_acceptance_20261216.json"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report_data, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        key: report_data[key]
        for key in (
            "room_id",
            "title",
            "duration_target_min",
            "actions",
            "ending_reached",
            "room_status",
            "ending_id",
            "ending_title",
            "clue_count",
            "resolved_nodes",
            "story_planning_before",
            "story_review_before",
            "eval_status",
            "failed_gates",
            "required_fact_recall_avg",
            "clue_source_visibility_avg",
            "foreshadowing_lifecycle",
        )
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"[saved] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
