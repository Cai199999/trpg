#!/usr/bin/env python3
"""运行期动态节点/结局真实模型验收（全新 SQLite 库，deepseek-flash）。"""

from __future__ import annotations

import copy
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _sync_blueprint_fixture(sheet: dict) -> None:
    blueprint = sheet.get("blueprint")
    if not isinstance(blueprint, dict):
        return
    stages = blueprint.get("stages")
    if not isinstance(stages, dict):
        return
    outline = (stages.get("outline") or {}).get("content")
    if not isinstance(outline, dict):
        return
    if "key_nodes" in sheet:
        outline["key_nodes"] = copy.deepcopy(sheet.get("key_nodes") or [])
    if "endings" in sheet:
        outline["endings"] = copy.deepcopy(sheet.get("endings") or [])
    from app.domain.story_blueprint import _canonical_hash, _refresh_blueprint_hash

    artifact = stages.get("outline") or {}
    artifact["content_hash"] = _canonical_hash(outline)
    _refresh_blueprint_hash(blueprint)


def _new_generated_room():
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService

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
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def run_dynamic_node_room() -> dict:
    from app.application.game_service import GameService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    room_id, profile = _new_generated_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = dict(room.run_sheet_json or {})
        first = sheet["key_nodes"][0]
        first_title = first["title"]
        target = first["links"][0]["to"]

    actions = [
        (
            f"我暂时离开主线，在检查「{first_title}」后转入灯塔屋顶这个新场景查看湿脚印，"
            "把它作为剧本外的新调查点，之后再回到原调查线"
        ),
        (
            f"我继续在「{first_title}」检查现场痕迹，然后转入灯塔屋顶的新场景调查，"
            "之后再回到原调查线"
        ),
        f"我在「{first_title}」仔细搜查线索，再转入灯塔屋顶的新调查点，最后回到主线",
    ]
    triggered = None
    for action in actions:
        service.act(room_id, action, profile_id=profile["id"])
        events = service.get_events(room_id)
        generated = [e for e in events if e["type"] == "story.node.generated"]
        if generated:
            triggered = generated[-1]["payload"]
            break
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        sheet = dict(room.run_sheet_json or {})
    events = service.get_events(room_id)
    narrations = [
        str((e.get("payload") or {}).get("text") or "")
        for e in events
        if e["type"] == "narrative.completed"
    ]
    dynamic_id = str((triggered or {}).get("node_id") or "")
    dynamic_node = next(
        (node for node in sheet.get("key_nodes", []) if node.get("id") == dynamic_id),
        None,
    )
    return {
        "room_id": room_id,
        "title": room.title,
        "first_node_title": first_title,
        "expected_return_target": target,
        "triggered": bool(triggered),
        "trigger_event": triggered or {},
        "dynamic_node": dynamic_node or {},
        "current_node_id": state.get("current_node_id"),
        "dynamic_nodes_created": state.get("dynamic_nodes_created") or [],
        "narrative_tail": narrations[-1][-260:] if narrations else "",
    }


def run_dynamic_ending_room() -> dict:
    from app.application.game_service import GameService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    room_id, profile = _new_generated_room()
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        sheet["endings"] = []
        sheet.pop("generated_ending", None)
        final_node = next(node for node in sheet["key_nodes"] if not node.get("links"))
        final_node["beats_required"] = 1
        state = dict(room.state_json or {})
        state["current_node_id"] = final_node["id"]
        state["node_beats"] = {final_node["id"]: 1}
        state["resolved_nodes"] = [
            node["id"] for node in sheet["key_nodes"] if node["id"] != final_node["id"]
        ]
        _sync_blueprint_fixture(sheet)
        room.run_sheet_json = sheet
        service.repo.update_state(session, room, state)
        final_title = final_node["title"]
        final_id = final_node["id"]

    segments = [part for part in re.split(r"[的与和·：\s]+", final_title) if len(part) >= 2]
    anchor = segments[0] if segments else final_title
    actions = [
        f"我检查「{anchor}」现场留下的所有痕迹，然后按调查结果在这里写出收束结局",
        "我检查现场痕迹并在这里收束故事",
    ]
    ending_payload = None
    for action in actions:
        service.act(room_id, action, profile_id=profile["id"])
        events = service.get_events(room_id)
        ending_events = [e for e in events if e["type"] == "ending.reached"]
        if ending_events:
            ending_payload = ending_events[-1]["payload"]
            break
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        status = room.status
    events = service.get_events(room_id)
    narrations = [
        str((e.get("payload") or {}).get("text") or "")
        for e in events
        if e["type"] == "narrative.completed"
    ]
    return {
        "room_id": room_id,
        "title": room.title,
        "final_node_title": final_title,
        "room_status": status,
        "ending_event": ending_payload or {},
        "ending_source": state.get("ending_source"),
        "ending_title": state.get("ending_title"),
        "narrative_tail": narrations[-1][-260:] if narrations else "",
    }


def main() -> int:
    from app.config import settings
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    dynamic_node = run_dynamic_node_room()
    dynamic_ending = run_dynamic_ending_room()
    report = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "dynamic_node": dynamic_node,
        "dynamic_ending": dynamic_ending,
    }
    out = ROOT / "data" / "golden" / "eval" / "dynamic_story_acceptance_20261216.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[saved] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
