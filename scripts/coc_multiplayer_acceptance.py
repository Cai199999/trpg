#!/usr/bin/env python3
"""P4-2 真实验收：CoC 多人房间（人类 KP + AI 辅助 / AI 主持 + AI 同伴）与 KP 称呼统一。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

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
        member = GameRepository().get_member_by_profile(
            session, room_id, profile_id
        )
        return member.id


def _room_record(room_id: int) -> tuple[dict, dict, list[dict]]:
    from sqlalchemy import select

    from app.application.game_service import GameService
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    service = GameService()
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        run_sheet = dict(room.run_sheet_json or {})
    events = service.get_events(room_id)
    return state, run_sheet, events


def _scenario_human_kp() -> dict:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.domain.errors import GameError
    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    gm = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    p2 = _ensure_profile("accept_mp_p2", "验收玩家二")
    p3 = _ensure_profile("accept_mp_p3", "验收玩家三")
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
    service.start(room_id, profile_id=gm["id"])
    start_elapsed = round(time.perf_counter() - started, 2)

    out_of_turn_error = ""
    try:
        service.act(room_id, "我抢先推门进入大厅", profile_id=p3)
    except GameError as exc:
        out_of_turn_error = exc.code
    action_log: list[dict] = []
    for profile_id, action in (
        (p2, "我举着手电检查大厅里的旧钟和墙上的家族画像"),
        (p3, "我观察壁炉附近的痕迹，并询问管家今晚的访客"),
    ):
        t0 = time.perf_counter()
        error = ""
        try:
            service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover - 验收脚本如实记录
            error = str(exc)
        action_log.append(
            {
                "profile_id": profile_id,
                "action": action,
                "error": error,
                "elapsed_seconds": round(time.perf_counter() - t0, 2),
            }
        )
    gm_assist = service.gm_assist(
        room_id,
        gm["id"],
        [{"role": "user", "content": "两名玩家都在大厅调查，我下一步怎样推进更自然？"}],
    )
    service.gm_assist_send(
        room_id, gm["id"], f"（KP 依据建议推进）{gm_assist['reply'][:160]}", assist_seq=gm_assist.get("event_seq")
    )
    service.send_gm_message(room_id, gm["id"], p2, "KP 密语：你注意到旧钟的指针停在同一刻。")
    summary = service.analytics_summary(room_id, gm["id"])
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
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
    p2_view = service.get_session(room_id, profile_id=p2)
    roles = sorted({message.role for message in p2_view.messages})
    gm_secret_roles = sorted(
        {
            message.role
            for message in p2_view.messages
            if message.kind == "gm"
        }
    )
    return {
        "room_id": room_id,
        "start_elapsed_seconds": start_elapsed,
        "out_of_turn_error": out_of_turn_error,
        "turn_violation_events": len(violation_events),
        "actions": action_log,
        "action_authors": [
            (event.payload_json or {}).get("author_name") for event in action_events
        ],
        "gm_assist_source": gm_assist.get("source"),
        "gm_assist_reply_preview": str(gm_assist.get("reply") or "")[:180],
        "assist_adoption": {
            "queries": summary.get("gm_assist_queries"),
            "narrations": summary.get("gm_narrations"),
            "rate": summary.get("assist_adoption_rate"),
        },
        "message_roles": roles,
        "gm_secret_roles": gm_secret_roles,
        "has_gm_or_dm_role": any(role in {"GM", "DM", "GM 密语", "DM 密语"} for role in roles),
        "current_node": state.get("current_node_id"),
        "room_status": room.status,
    }


def _scenario_ai_host_with_companion() -> dict:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.session import db_session
    from sqlalchemy import select

    host = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    p2 = _ensure_profile("accept_mp_p2", "验收玩家二")
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=host["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character={"source": "pregen", "id": "william_harper"},
            dm_mode=False,
            visibility="public",
        )
    )
    RoomService().join_room(
        room_id, p2, {"source": "pregen", "id": "ada_morrow"}
    )
    ai_member_id = RoomService().add_ai_member(
        room_id,
        host["id"],
        character={"source": "pregen", "id": "lucas_fenn"},
    )
    RoomService().set_ready(room_id, p2, True)
    service = GameService()
    started = time.perf_counter()
    service.start(room_id, profile_id=host["id"])
    start_elapsed = round(time.perf_counter() - started, 2)
    action_log: list[dict] = []
    for profile_id, action in (
        (host["id"], "我检查大厅旧钟与画像"),
        (p2, "我观察管家和门口留下的脚印"),
    ):
        t0 = time.perf_counter()
        error = ""
        try:
            service.act(room_id, action, profile_id=profile_id)
        except Exception as exc:  # pragma: no cover
            error = str(exc)
        action_log.append(
            {
                "profile_id": profile_id,
                "action": action,
                "error": error,
                "elapsed_seconds": round(time.perf_counter() - t0, 2),
            }
        )
    proposal = service.ai_player_action(
        room_id, host["id"], member_id=ai_member_id
    )
    accepted = None
    if proposal.get("proposal_id"):
        try:
            service.accept_ai_proposal(
                room_id, host["id"], proposal["proposal_id"]
            )
            accepted = True
        except Exception as exc:  # pragma: no cover
            accepted = str(exc)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        events = list(
            session.scalars(
                select(Event)
                .where(Event.room_id == room_id)
                .order_by(Event.seq)
            ).all()
        )
    event_types: dict[str, int] = {}
    for event in events:
        event_types[event.type] = event_types.get(event.type, 0) + 1
    ai_messages = [
        event.payload_json or {}
        for event in events
        if event.type == "room.chat"
        and (event.payload_json or {}).get("ai") is True
    ]
    return {
        "room_id": room_id,
        "start_elapsed_seconds": start_elapsed,
        "actions": action_log,
        "ai_member_id": ai_member_id,
        "ai_proposal": {
            "status": proposal.get("status"),
            "proposal_id": proposal.get("proposal_id"),
            "action_preview": str(proposal.get("action") or "")[:120],
        },
        "accepted": accepted,
        "ai_messages": len(ai_messages),
        "event_types": event_types,
        "current_node": state.get("current_node_id"),
        "room_status": room.status,
    }


def main() -> int:
    from app.config import settings
    from app.infrastructure.db.session import init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    human_kp = _scenario_human_kp()
    ai_host = _scenario_ai_host_with_companion()
    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "scenario_human_kp_two_players_ai_assist": human_kp,
        "scenario_ai_host_two_players_ai_companion": ai_host,
    }
    out_path = (
        ROOT / "data" / "golden" / "eval" / "coc_multiplayer_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    ok = (
        human_kp["out_of_turn_error"] == "NOT_YOUR_TURN"
        and human_kp["turn_violation_events"] >= 1
        and all(not item["error"] for item in human_kp["actions"])
        and human_kp["gm_assist_source"] == "llm_kp_assist"
        and not human_kp["has_gm_or_dm_role"]
        and human_kp["gm_secret_roles"] == ["KP 密语"]
        and all(not item["error"] for item in ai_host["actions"])
        and ai_host["ai_messages"] >= 1
    )
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
