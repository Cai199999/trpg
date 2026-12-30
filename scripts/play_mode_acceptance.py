#!/usr/bin/env python3
"""调查/饰演模式与筹备候选角色真实模型验收（deepseek-flash，不用 mock）。"""

from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / "data" / "golden" / "eval" / "play_mode_acceptance_20261222.json"
from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()
os.environ["DATABASE_URL"] = os.environ["MYSQL_TEST_URL"]
os.environ["AGENT_WORKER_ENABLED"] = "false"
os.environ["AI_AUTOPLAY_ENABLED"] = "false"
os.environ["ANALYTICS_ENABLED"] = "false"
os.environ["TURN_TIMEOUT_ENABLED"] = "false"
os.environ["WORLD_CLOCK_ENABLED"] = "false"
reset_mysql_schema()


def main() -> int:
    from app.application.game_service import GameService
    from app.application.prep_character_service import PrepCharacterService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_generator_service import StoryGeneratorService
    from app.application.story_prep_service import StoryPrepService
    from app.config import settings
    from app.infrastructure.content.loader import ContentPackLoader
    from app.infrastructure.db.models import Character, Profile, Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db
    from sqlalchemy import select

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("[FAIL] 必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    model_label = (
        settings.story_draft_model
        or settings.deepseek_model
        or settings.character_agent_model
    )
    result: dict = {
        "model": settings.story_draft_model or settings.deepseek_model,
        "character_agent_model": settings.character_agent_model
        or settings.deepseek_model,
        "scenarios": {},
        "passed": False,
    }
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        checks.append((name, bool(ok), detail))
        print(f"[{'ok' if ok else 'FAIL'}] {name} {detail}")

    profiles = {item["slot"]: item for item in ProfileService().ensure_profiles()}
    coc = profiles["coc"]
    custom = profiles["custom"]

    # 一位可直接加入 custom 房间的第二玩家（非正式 slot，仅验收用）。
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        second = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "custom2"
            )
        )
    if second is None:
        with db_session() as session:
            user = GameRepository().get_or_create_demo_user(session)
            p2 = Profile(
                user_id=user.id,
                slot="custom2",
                family="custom",
                display_name="验收玩家二",
            )
            session.add(p2)
            session.flush()
            second_id = p2.id
    else:
        second_id = int(second.id)

    # 1) 调查模式：故事生成剥离具体玩家角色，角色默认不注入。
    sheet = copy.deepcopy(
        ContentPackLoader().get("core_coc7e", "1.0.0").pregen("william_harper").sheet
    )
    sheet["name"] = "林默"
    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        character = Character(
            owner_id=user.id,
            profile_id=coc["id"],
            ruleset_id="coc7e",
            ruleset_version="1.0",
            schema_version="1.0",
            content_pack_id="core_coc7e",
            content_pack_version="1.0.0",
            name=sheet["name"],
            sheet_json=sheet,
            origin="lobby",
            tags_json=[],
            status="active",
            version=1,
        )
        session.add(character)
        session.flush()
        character_id = character.id
    inv_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=coc["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            story_source="generated",
            play_mode="investigation",
            tags=["cosmic_horror", "dark", "investigation"],
            difficulty="standard",
            time_target_min=30,
            adventure="雨夜港口旧仓库连续有人失踪，调查者要查清潮汐与钟声背后的真相",
            character={"source": "library", "character_id": character_id},
        )
    )
    with db_session() as session:
        room = session.get(Room, inv_room_id)
        run_sheet = dict(room.run_sheet_json or {})
        state = dict(room.state_json or {})
        premise = str(run_sheet.get("premise") or "")
        opening = str(run_sheet.get("opening") or "")
        draft_source = str(run_sheet.get("draft_source") or "")
        draft_model = str(run_sheet.get("draft_model") or "")
    inv_check = (
        state.get("play_mode") == "investigation"
        and draft_source == "llm"
        and "deepseek-flash" in (draft_model or model_label)
        and "林默" not in f"{premise} {opening}"
    )
    result["scenarios"]["investigation_generation"] = {
        "room_id": inv_room_id,
        "play_mode": state.get("play_mode"),
        "draft_source": draft_source,
        "draft_model": draft_model,
        "title": run_sheet.get("title"),
        "premise": premise[:400],
        "opening": opening[:400],
        "character_name_in_story": "林默" in f"{premise} {opening}",
        "story_injection": room_injection(inv_room_id),
    }
    check("调查模式真实模型生成且剥离玩家角色", inv_check, draft_source)
    check(
        "调查模式角色默认不注入",
        room_injection(inv_room_id) == "none",
        room_injection(inv_room_id),
    )

    # 2) 饰演模式人类 KP 房间：筹备对话 + 按需调用角色 Agent 生成候选角色。
    rp_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=custom["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            play_mode="roleplay",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            dm_mode=True,
            visibility="public",
        )
    )
    RoomService().join_room(rp_room_id, second_id, {"source": "pregen", "id": "reporter"})

    service = GameService()
    prep_chat = service.story_chat(
        rp_room_id,
        custom["id"],
        [{"role": "user", "content": "帮我把灯塔看守人的动机再打磨得更具体一些"}],
    )
    check(
        "饰演模式筹备对话真实模型返回",
        prep_chat.get("source") == "llm_story_prep"
        and bool(str(prep_chat.get("reply") or "").strip()),
        str(prep_chat.get("source")),
    )

    generated = PrepCharacterService().generate(
        rp_room_id,
        custom["id"],
        prompt="角色最好与旧灯塔看守人有旧交，不要写死为主角",
    )
    item = generated["item"]
    prep_source = item.get("source") or ""
    check(
        "筹备 Agent 调用角色 Agent 生成候选角色",
        bool(item.get("name"))
        and bool(item.get("story"))
        and bool(item.get("secret_line"))
        and prep_source not in {"mock", "fallback_to_mock"},
        prep_source,
    )
    kp_view = GameService().get_session(rp_room_id, profile_id=custom["id"])
    player_view = GameService().get_session(rp_room_id, profile_id=second_id)
    kp_item = (kp_view.state.get("prep_characters") or [{}])[0]
    player_item = (player_view.state.get("prep_characters") or [{}])[0]
    check(
        "KP 可见暗线、未准备玩家不可见暗线且不下发角色卡",
        bool(kp_item.get("secret_line"))
        and not player_item.get("secret_line")
        and bool(player_item.get("story"))
        and "sheet" not in player_item,
    )
    result["scenarios"]["roleplay_prep_character"] = {
        "room_id": rp_room_id,
        "story_prep_source": prep_chat.get("source"),
        "story_prep_reply": str(prep_chat.get("reply") or "")[:500],
        "prep_character": {
            "id": item.get("id"),
            "name": item.get("name"),
            "occupation": item.get("occupation"),
            "story": item.get("story"),
            "secret_line": item.get("secret_line"),
            "source": prep_source,
        },
        "kp_sees_secret": bool(kp_item.get("secret_line")),
        "player_sees_secret_before_ready": bool(player_item.get("secret_line")),
    }

    # 3) 调查模式人类 KP 筹备对话：确认 prompt 中带有调查模式约束并真实调用模型。
    inv_dm_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=custom["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            play_mode="investigation",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="海雾里的小岛灯塔播报着十年前的船名，调查者要查清航道事故",
            dm_mode=True,
            visibility="public",
        )
    )
    inv_prep_chat = service.story_chat(
        inv_dm_room_id,
        custom["id"],
        [{"role": "user", "content": "请把故事梗概往独立、高质量的调查事件方向收紧"}],
    )
    check(
        "调查模式筹备对话真实模型返回",
        inv_prep_chat.get("source") == "llm_story_prep"
        and bool(str(inv_prep_chat.get("reply") or "").strip()),
        str(inv_prep_chat.get("source")),
    )
    result["scenarios"]["investigation_story_prep"] = {
        "room_id": inv_dm_room_id,
        "source": inv_prep_chat.get("source"),
        "reply": str(inv_prep_chat.get("reply") or "")[:500],
    }

    result["checks"] = [
        {"name": name, "passed": ok, "detail": detail}
        for name, ok, detail in checks
    ]
    result["passed"] = all(ok for _, ok, _ in checks)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"acceptance output: {OUTPUT}")
    return 0 if result["passed"] else 1


def room_injection(room_id: int) -> str:
    from sqlalchemy import select

    from app.infrastructure.db.models import RoomCharacter
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        row = session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )
        return str(row.story_injection) if row is not None else ""


def _room(room_id: int):
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        return session.get(Room, room_id)


if __name__ == "__main__":
    raise SystemExit(main())
