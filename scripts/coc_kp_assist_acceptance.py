#!/usr/bin/env python3
"""P4-1 真实验收：CoC 多人人类 KP 房间 + AI 辅助 KP（deepseek-flash）+ 采纳/反馈链路。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _second_profile() -> int:
    from sqlalchemy import select

    from app.infrastructure.db.models import Profile
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "accept_kp_p2"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="accept_kp_p2",
                family="coc",
                display_name="验收玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def main() -> int:
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.infrastructure.db.models import Event, Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    profiles = {
        item["slot"]: item for item in ProfileService().ensure_profiles()
    }
    gm_id = profiles["coc"]["id"]
    player_id = _second_profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm_id,
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_sleepless_castle",
            character=None,
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(room_id, player_id, None)
    service = GameService()
    brief = service.story_chat(room_id, gm_id, [])["brief"]
    service.publish_gm_room(room_id, gm_id, brief)
    RoomService().set_room_character(
        room_id, player_id, {"source": "pregen", "id": "ada_morrow"}
    )
    with db_session() as session:
        member = GameRepository().get_member_by_profile(session, room_id, player_id)
        member_id = member.id
    service.decide_member_character(room_id, gm_id, member_id, approve=True)
    RoomService().set_ready(room_id, player_id, True)

    started = time.perf_counter()
    view = service.start(room_id, profile_id=gm_id)
    start_elapsed = round(time.perf_counter() - started, 2)

    action_started = time.perf_counter()
    try:
        action_view = service.act(
            room_id,
            "我举着手电检查大厅里的旧钟和墙上的家族画像，留意有没有被动过的痕迹",
            profile_id=player_id,
        )
        action_error = ""
    except Exception as exc:  # pragma: no cover - 验收脚本如实记录
        action_view = view
        action_error = str(exc)
    action_elapsed = round(time.perf_counter() - action_started, 2)

    assist_started = time.perf_counter()
    question = "玩家刚在大厅调查旧钟和画像。作为 KP，我下一步怎样推进更自然，同时保持压迫感？"
    assist = service.gm_assist(
        room_id,
        gm_id,
        [{"role": "user", "content": question}],
    )
    assist_elapsed = round(time.perf_counter() - assist_started, 2)
    with db_session() as session:
        assist_event = session.scalar(
            __import__("sqlalchemy").select(Event)
            .where(Event.room_id == room_id, Event.type == "gm.assist")
            .order_by(Event.seq.desc())
            .limit(1)
        )
        assist_payload = dict(assist_event.payload_json or {}) if assist_event else {}
        event_channel = assist_event.channel if assist_event else ""
        event_visibility = assist_event.visibility if assist_event else ""

    # 采纳建议：GM 把建议改写成旁白发到桌面，assist_seq 绑定用于采纳率。
    adopted_text = f"（GM 依据建议推进）{assist['reply'][:300]}"
    service.gm_assist_send(
        room_id,
        gm_id,
        adopted_text,
        assist_seq=assist.get("event_seq"),
    )
    summary = service.analytics_summary(room_id, gm_id)
    feedback = service.submit_agent_message_feedback(
        profile_id=gm_id,
        room_id=room_id,
        agent_type="kp_agent",
        message_id=f"gm-assist-{assist.get('event_seq')}",
        rating="up",
        comment="KP 辅助建议可执行",
        reason_tags=["helpful"],
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})

    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "ruleset_id": "coc7e",
        "module_id": "the_sleepless_castle",
        "dm_mode": True,
        "start_elapsed_seconds": start_elapsed,
        "action_elapsed_seconds": action_elapsed,
        "action_error": action_error,
        "current_node": state.get("current_node_id"),
        "gm_assist": {
            "elapsed_seconds": assist_elapsed,
            "source": assist.get("source"),
            "reply": assist.get("reply", ""),
            "event_seq": assist.get("event_seq"),
            "event_payload_source": assist_payload.get("from"),
            "event_usage": assist_payload.get("usage"),
            "event_llm_error": assist_payload.get("llm_error", ""),
            "event_channel": event_channel,
            "event_visibility": event_visibility,
        },
        "adoption": {
            "gm_assist_queries": summary.get("gm_assist_queries"),
            "gm_narrations": summary.get("gm_narrations"),
            "assist_adoption_rate": summary.get("assist_adoption_rate"),
        },
        "kp_feedback": {
            "target_id": feedback.get("target_id"),
            "score": feedback.get("score"),
            "reason_tags": feedback.get("reason_tags"),
            "note": feedback.get("note"),
        },
        "room_status": room.status,
    }
    out_path = (
        ROOT / "data" / "golden" / "eval" / "coc_kp_assist_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    if out["gm_assist"]["source"] != "llm_kp_assist" or not out["gm_assist"]["reply"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
