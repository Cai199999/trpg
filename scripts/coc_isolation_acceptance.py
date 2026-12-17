#!/usr/bin/env python3
"""P4-2 补充真实验收：CoC 分头场景 / 私密线索 / 暗线隔离。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def _ensure_profile(slot: str, display_name: str) -> int:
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
                family="coc",
                display_name=display_name,
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return profile.id


def main() -> int:
    from sqlalchemy import select

    from app.application.context_service import ContextService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.secret_thread_service import SecretThreadService
    from app.config import settings
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    host = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    p2 = _ensure_profile("accept_iso_p2", "隔离验收玩家二")
    p1_id = host["id"]
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=p1_id,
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
    RoomService().set_ready(room_id, p2, True)
    repo = GameRepository()
    secrets_map = {
        p1_id: "我其实是被派来偷灯塔的。",
        p2: "我认识守塔人的女儿。",
    }
    with db_session() as session:
        room = session.get(Room, room_id)
        for profile_id, secret in secrets_map.items():
            member = repo.get_member_by_profile(session, room_id, profile_id)
            room_character = repo.get_room_character_for_member(
                session, room.id, member.id
            )
            sheet = dict(room_character.state_json or {})
            sheet["secret_line"] = secret
            room_character.state_json = sheet
    service = GameService()
    service.start(room_id, profile_id=p1_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        shared_before = dict(room.state_json or {}).get("current_node_id")

    solo_action = "我独自绕到塔楼后面，检查有没有人跟踪。"
    t0 = time.perf_counter()
    solo_error = ""
    try:
        solo_view = service.act(
            room_id, solo_action, profile_id=p1_id, visibility="solo"
        )
    except Exception as exc:  # pragma: no cover
        solo_view = None
        solo_error = str(exc)
    solo_elapsed = round(time.perf_counter() - t0, 2)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        shared_after = state.get("current_node_id")
        scene_membership = dict(state.get("scene_membership") or {})
    p1_view = service.get_session(room_id, profile_id=p1_id)
    p2_view = service.get_session(room_id, profile_id=p2)
    p1_visible = service.get_visible_events(room_id, profile_id=p1_id)
    p2_visible = service.get_visible_events(room_id, profile_id=p2)
    p2_visible_text = json.dumps(p2_visible, ensure_ascii=False)
    solo_narration = ""
    if solo_view is not None:
        narration_messages = [
            message.text
            for message in solo_view.messages
            if message.kind == "narration"
        ]
        if narration_messages:
            solo_narration = str(narration_messages[-1] or "")
    solo = {
        "action": solo_action,
        "error": solo_error,
        "elapsed_seconds": solo_elapsed,
        "shared_node_before": shared_before,
        "shared_node_after": shared_after,
        "shared_node_unchanged": shared_before == shared_after,
        "solo_scene_membership": scene_membership.get(str(p1_id)),
        "p2_sees_action_in_view": any(
            solo_action in str(message.text) for message in p2_view.messages
        ),
        "p1_sees_action_in_view": any(
            solo_action in str(message.text) for message in p1_view.messages
        ),
        "p1_visible_has_action": solo_action in json.dumps(
            p1_visible, ensure_ascii=False
        ),
        "p2_visible_has_action": solo_action in p2_visible_text,
        "p2_visible_has_solo_narration": bool(solo_narration)
        and solo_narration[:40] in p2_visible_text,
        "solo_narration_preview": solo_narration[:160],
    }

    # 私密线索/暗线线程：o1 打开并走真实模型首聊/回复，o2 打开另一线程用于隔离对照。
    thread_service = SecretThreadService(repo)
    with db_session() as session:
        room = session.get(Room, room_id)
        member1 = repo.get_member_by_profile(session, room_id, p1_id)
        opened1 = thread_service.open_thread(
            session,
            room,
            member1,
            {
                "reason": "你听见有人喊出暗线里的名字",
                "public_summary": "队伍在旧宅大厅",
                "options": ["承认", "隐瞒"],
                "deadline_node_id": str(shared_before or ""),
            },
        )
    thread_id = str(opened1.get("thread_id") or "")
    thread_open_error = ""
    if thread_id:
        try:
            thread_service.process_open(thread_id)
            thread_service.enqueue_reply(thread_id, "隐瞒")
            thread_service.process_reply_by_id(thread_id, "隐瞒")
        except Exception as exc:  # pragma: no cover
            thread_open_error = str(exc)
    p1_visible_after = service.get_visible_events(room_id, profile_id=p1_id)
    p2_visible_after = service.get_visible_events(room_id, profile_id=p2)
    p1_events_text = json.dumps(p1_visible_after, ensure_ascii=False)
    p2_events_text = json.dumps(p2_visible_after, ensure_ascii=False)
    with db_session() as session:
        room = session.get(Room, room_id)
        ctx_p1 = ContextService(repo).build(
            session, room, "action", "继续", viewer_profile_id=p1_id
        )
        ctx_p2 = ContextService(repo).build(
            session, room, "action", "继续", viewer_profile_id=p2
        )
    secret_line = secrets_map[p1_id]
    secret = {
        "thread_id": thread_id,
        "open_error": thread_open_error,
        "p1_visible_has_gm_private": any(
            event.get("type") == "gm.message" for event in p1_visible_after
        ),
        "p2_visible_has_gm_private": any(
            event.get("type") == "gm.message" for event in p2_visible_after
        ),
        "secret_line_in_p1_events": secret_line in p1_events_text,
        "secret_line_in_p2_events": secret_line in p2_events_text,
        "other_secret_in_p2_context": secrets_map[p1_id] in str(ctx_p2),
        "p2_context_secret_empty": ctx_p2.get("secret") == [],
        "p1_context_secret_count": len(ctx_p1.get("secret") or []),
        "p2_view_secret_thread": p2_view.secret_thread is not None,
    }

    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "ruleset_id": "coc7e",
        "module_id": "the_sleepless_castle",
        "solo_scene": solo,
        "secret_isolation": secret,
    }
    out_path = (
        ROOT / "data" / "golden" / "eval" / "coc_isolation_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    ok = (
        not solo["error"]
        and solo["shared_node_unchanged"]
        and solo["p1_sees_action_in_view"]
        and not solo["p2_sees_action_in_view"]
        and solo["p1_visible_has_action"]
        and not solo["p2_visible_has_action"]
        and not solo["p2_visible_has_solo_narration"]
        and secret["p1_visible_has_gm_private"]
        and not secret["p2_visible_has_gm_private"]
        and not secret["secret_line_in_p2_events"]
        and not secret["other_secret_in_p2_context"]
        and secret["p2_context_secret_empty"]
    )
    return 0 if ok else 3


if __name__ == "__main__":
    raise SystemExit(main())
