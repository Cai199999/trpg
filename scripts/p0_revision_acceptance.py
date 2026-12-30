#!/usr/bin/env python3
"""P0 修订真实模型验收：recovery 节点触发 + ending_generated 兜底完整收束。

使用 MySQL 测试库（脚本会重建 trpg_test 结构），例如：
    MYSQL_TEST_URL=mysql+pymysql://user:pass@127.0.0.1:3306/trpg_test?charset=utf8mb4 \
      .venv/bin/python scripts/p0_revision_acceptance.py

脚本只做两类“验收夹具”：
- recovery 房间：把 kn_01 的唯一出口改成不可满足条件并预置提示耗尽；
- ending 房间：清空预设 endings，验证运行时 generated 结局兜底。

其余开局、规划、检定、叙事全部由真实模型 `deepseek-flash` 完成。
"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()


def _sync_blueprint_fixture(sheet: dict[str, Any]) -> None:
    """验收夹具改了 run_sheet 图/结局后同步 blueprint，避免把夹具改动误报为漂移。"""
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


def _last_events(service, room_id: int, event_type: str) -> list[dict[str, Any]]:
    return [e for e in service.get_events(room_id) if e["type"] == event_type]


def _new_profile():
    from app.application.profile_service import ProfileService

    return next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == "custom"
    )


def run_recovery_room() -> dict[str, Any]:
    from app.application.game_service import GameService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    profile = _new_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    service.start(room_id, profile_id=profile["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        state["current_node_id"] = "kn_01"
        state["guide_attempts"] = {"kn_01": 10}
        state["turns_since_progress"] = 10
        sheet = copy.deepcopy(room.run_sheet_json or {})
        for node in sheet.get("key_nodes", []):
            if node.get("id") == "kn_01":
                node["links"] = [
                    {
                        "to": "kn_02",
                        "kind": "clue",
                        "condition": "flag:never_happens",
                    }
                ]
        _sync_blueprint_fixture(sheet)
        room.run_sheet_json = sheet
        service.repo.update_state(session, room, state)

    actions = [
        "我处理地下室铁门，试着把门打开",
        "我检查地下室铁门的门锁并撬开它",
        "我用力推开地下室铁门",
    ]
    actor_result = None
    for action in actions:
        service.act(room_id, action, profile_id=profile["id"])
        if _last_events(service, room_id, "recovery.node.created"):
            actor_result = action
            break

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        sheet = dict(room.run_sheet_json or {})
    recovery_events = _last_events(service, room_id, "recovery.node.created")
    if not recovery_events:
        raise RuntimeError("真实模型验收失败：未触发 recovery.node.created")
    recovery_node_id = str(state.get("current_node_id") or "")
    recovery_node = next(
        (
            node
            for node in sheet.get("key_nodes", [])
            if node.get("id") == recovery_node_id
        ),
        None,
    )
    if recovery_node is None or recovery_node.get("kind") != "recovery":
        raise RuntimeError(
            f"真实模型验收失败：当前节点不是 recovery 节点：{recovery_node_id}"
        )
    narrations = [
        str((event.get("payload") or {}).get("text") or "")
        for event in _last_events(service, room_id, "narrative.completed")
    ]
    result = {
        "room_id": room_id,
        "title": room.title,
        "action_that_triggered": actor_result,
        "recovery_event": recovery_events[-1]["payload"],
        "recovery_node_id": recovery_node_id,
        "recovery_node_title": recovery_node.get("title"),
        "clock_min": state.get("clock_min"),
        "recovery_scars": state.get("recovery_scars"),
        "narrative_tail": narrations[-1][-300:] if narrations else "",
    }
    return result


def run_ending_fallback_room() -> dict[str, Any]:
    from app.application.game_service import GameService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    profile = _new_profile()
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
        sheet["endings"] = []
        sheet.pop("generated_ending", None)
        final_node = next(
            node for node in sheet.get("key_nodes", []) if not node.get("links")
        )
        final_node["beats_required"] = 1
        state = dict(room.state_json or {})
        state["current_node_id"] = final_node["id"]
        state["node_beats"] = {final_node["id"]: 1}
        state["resolved_nodes"] = [
            node["id"]
            for node in sheet.get("key_nodes", [])
            if node["id"] != final_node["id"]
        ]
        _sync_blueprint_fixture(sheet)
        room.run_sheet_json = sheet
        service.repo.update_state(session, room, state)
        final_title = str(final_node.get("title") or "")

    segments = [
        part
        for part in __import__("re").split(r"[的与和·：\s]+", final_title)
        if len(part) >= 2
    ]
    anchor = segments[0] if segments else final_title
    actions = [
        f"我检查{anchor}现场留下的所有痕迹，并做出最后决定",
        f"我在{anchor}仔细搜查线索，然后结束这场调查",
        "我检查现场痕迹并做出最后决定，让调查在此收束",
    ]
    actor_result = None
    for action in actions:
        service.act(room_id, action, profile_id=profile["id"])
        if _last_events(service, room_id, "ending.reached"):
            actor_result = action
            break

    ending_events = _last_events(service, room_id, "ending.reached")
    if not ending_events:
        raise RuntimeError("真实模型验收失败：未触发 ending.reached")
    ending_event = ending_events[-1]
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        status = room.status
    if ending_event["payload"].get("ending_id") != "ending_generated":
        raise RuntimeError(
            f"真实模型验收失败：结局不是 ending_generated：{ending_event['payload']}"
        )
    if status != "ended":
        raise RuntimeError(f"真实模型验收失败：房间未收束，status={status}")
    narrations = [
        str((event.get("payload") or {}).get("text") or "")
        for event in _last_events(service, room_id, "narrative.completed")
    ]
    return {
        "room_id": room_id,
        "title": room.title,
        "final_node_title": final_title,
        "action_that_triggered": actor_result,
        "ending_event": ending_event["payload"],
        "room_status": status,
        "ending_kind": state.get("ending_kind"),
        "ending_title": state.get("ending_title"),
        "ending_epilogue": state.get("ending_epilogue"),
        "narrative_tail": narrations[-1][-300:] if narrations else "",
    }


def main() -> int:
    from app.config import settings
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型（非 mock）且配置 DEEPSEEK_API_KEY")
        return 2
    reset_mysql_schema()
    init_db()
    recovery = run_recovery_room()
    ending = run_ending_fallback_room()
    report = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "recovery": recovery,
        "ending_fallback": ending,
    }
    out = ROOT / "data" / "golden" / "eval" / "p0_revision_acceptance_20261216.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[saved] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
