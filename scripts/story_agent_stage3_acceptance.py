#!/usr/bin/env python3
"""Stage 3 真实验收：拆分后的对局主持 Agent 新房间回归。

场景：
1. AI 主持（非 dm_mode）新 CoC 房间：start + 一回合 action，核对叙事与工具落库；
2. 人类 KP（dm_mode）+ 2 名玩家：开局、一名玩家行动、AI 辅助 KP 与 KP 密语，
   核对多人角色隔离与事件链。
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ensure_profile(slot: str, display_name: str, family: str = "coc") -> int:
    from sqlalchemy import select

    from app.infrastructure.db.models import Profile
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == slot)
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot=slot,
                family=family,
                display_name=display_name,
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def _member_id(room_id: int, profile_id: int) -> int:
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        member = GameRepository().get_member_by_profile(session, room_id, profile_id)
        return member.id


def _latest_narration(view: Any) -> str:
    narrations = [
        str(message.text or "")
        for message in (view.messages if view is not None else [])
        if getattr(message, "kind", "") == "narration"
    ]
    return narrations[-1] if narrations else ""


def _event_counts(room_id: int) -> dict[str, int]:
    from sqlalchemy import select

    from app.infrastructure.db.models import Event
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        events = list(
            session.scalars(select(Event).where(Event.room_id == room_id)).all()
        )
    counts: dict[str, int] = {}
    for event in events:
        counts[event.type] = counts.get(event.type, 0) + 1
    return counts


def _scenario_ai_host() -> dict[str, Any]:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    host = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=host["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
            dm_mode=False,
            visibility="public",
        )
    )
    service = GameService()
    started = time.perf_counter()
    start_view = service.start(room_id, profile_id=host["id"])
    start_elapsed = round(time.perf_counter() - started, 2)
    opening = _latest_narration(start_view)

    action = "我检查钟楼入口的门锁和台阶上的灰尘，寻找最近有人来过的痕迹。"
    action_started = time.perf_counter()
    action_error = ""
    action_view = None
    try:
        action_view = service.act(room_id, action, profile_id=host["id"])
    except Exception as exc:  # pragma: no cover - 验收如实记录
        action_error = str(exc)
    action_elapsed = round(time.perf_counter() - action_started, 2)
    narration = _latest_narration(action_view)
    roles = sorted({message.role for message in action_view.messages}) if action_view else []
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        status = room.status
    counts = _event_counts(room_id)
    return {
        "room_id": room_id,
        "start_elapsed_seconds": start_elapsed,
        "opening_narration": opening,
        "action": action,
        "action_elapsed_seconds": action_elapsed,
        "action_error": action_error,
        "action_narration": narration,
        "message_roles": roles,
        "current_node": state.get("current_node_id"),
        "room_status": status,
        "event_types": counts,
        "passed": bool(
            not action_error
            and opening.strip()
            and narration.strip()
            and counts.get("action.declared", 0) >= 1
            and counts.get("narrative.completed", 0) >= 2
            and counts.get("turn.invalid", 0) == 0
        ),
    }


def _scenario_human_kp_multiplayer() -> dict[str, Any]:
    from sqlalchemy import select

    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.domain.errors import GameError
    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.session import db_session

    gm = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    p2 = _ensure_profile("accept_stage3_p2", "验收玩家二")
    p3 = _ensure_profile("accept_stage3_p3", "验收玩家三")
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character=None,
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(room_id, p2, None)
    RoomService().join_room(room_id, p3, None)
    service = GameService()
    brief = service.story_chat(room_id, gm["id"], [])["brief"]
    service.publish_gm_room(room_id, gm["id"], brief)
    RoomService().set_room_character(
        room_id, p2, {"source": "pregen", "id": "william_harper"}
    )
    RoomService().set_room_character(
        room_id, p3, {"source": "pregen", "id": "ada_morrow"}
    )
    service.decide_member_character(room_id, gm["id"], _member_id(room_id, p2), True)
    service.decide_member_character(room_id, gm["id"], _member_id(room_id, p3), True)
    RoomService().set_ready(room_id, p2, True)
    RoomService().set_ready(room_id, p3, True)
    started = time.perf_counter()
    start_view = service.start(room_id, profile_id=gm["id"])
    start_elapsed = round(time.perf_counter() - started, 2)
    opening = _latest_narration(start_view)

    out_of_turn_error = ""
    try:
        service.act(room_id, "我抢先推门进入大厅", profile_id=p3)
    except GameError as exc:
        out_of_turn_error = exc.code

    action = "我举着手电检查大厅里的旧钟和墙上的家族画像。"
    action_started = time.perf_counter()
    action_error = ""
    action_view = None
    try:
        action_view = service.act(room_id, action, profile_id=p2)
    except Exception as exc:  # pragma: no cover
        action_error = str(exc)
    action_elapsed = round(time.perf_counter() - action_started, 2)
    action_narration = _latest_narration(action_view)

    assist = service.gm_assist(
        room_id,
        gm["id"],
        [{"role": "user", "content": "玩家正在检查大厅旧钟，我下一步怎样推进更自然？"}],
    )
    secret_error = ""
    try:
        service.send_gm_message(
            room_id, gm["id"], p2, "KP 密语：你注意到旧钟的指针停在同一刻。"
        )
    except Exception as exc:  # pragma: no cover
        secret_error = str(exc)

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        status = room.status
        action_events = list(
            session.scalars(
                select(Event)
                .where(Event.room_id == room_id, Event.type == "action.declared")
                .order_by(Event.seq)
            ).all()
        )
        violation_events = list(
            session.scalars(
                select(Event).where(
                    Event.room_id == room_id, Event.type == "turn.violation"
                )
            ).all()
        )
    counts = _event_counts(room_id)
    p2_view = service.get_session(room_id, profile_id=p2)
    p3_view = service.get_session(room_id, profile_id=p3)
    p2_roles = sorted({message.role for message in p2_view.messages})
    p3_roles = sorted({message.role for message in p3_view.messages})
    p2_has_secret = any(
        "KP 密语" in str(message.text or "")
        for message in p2_view.messages
    )
    p3_has_secret = any(
        "KP 密语" in str(message.text or "")
        for message in p3_view.messages
    )
    return {
        "room_id": room_id,
        "start_elapsed_seconds": start_elapsed,
        "opening_narration": opening,
        "out_of_turn_error": out_of_turn_error,
        "turn_violation_events": len(violation_events),
        "action": action,
        "action_elapsed_seconds": action_elapsed,
        "action_error": action_error,
        "action_narration": action_narration,
        "action_authors": [
            (event.payload_json or {}).get("author_name") for event in action_events
        ],
        "gm_assist_source": assist.get("source"),
        "gm_assist_reply_preview": str(assist.get("reply") or "")[:200],
        "secret_error": secret_error,
        "p2_message_roles": p2_roles,
        "p3_message_roles": p3_roles,
        "p2_has_kp_secret": p2_has_secret,
        "p3_has_kp_secret": p3_has_secret,
        "current_node": state.get("current_node_id"),
        "room_status": status,
        "event_types": counts,
        "passed": bool(
            not action_error
            and opening.strip()
            and action_narration.strip()
            and out_of_turn_error == "NOT_YOUR_TURN"
            and assist.get("source") == "llm_kp_assist"
            and not secret_error
            and p2_has_secret
            and not p3_has_secret
            and counts.get("turn.invalid", 0) == 0
            and all(role not in {"GM", "DM"} for role in p2_roles)
        ),
    }


def main() -> int:
    from app.config import settings
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    ai_host = _scenario_ai_host()
    human_kp = _scenario_human_kp_multiplayer()
    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "host_agent_model": settings.host_agent_model or settings.deepseek_model,
        "host_agent_prompt_version": settings.host_agent_prompt_version,
        "scenario_ai_host_action": ai_host,
        "scenario_human_kp_multiplayer": human_kp,
        "passed": bool(ai_host["passed"] and human_kp["passed"]),
    }
    out_path = ROOT / "data" / "golden" / "eval" / "story_agent_stage3_acceptance_20261221.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0 if out["passed"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
