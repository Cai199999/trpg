#!/usr/bin/env python3
"""Stage 2 真实验收：故事筹备 LLM 助手 + 主持侧 StoryPackage 只读输入。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from app.application.context_service import ContextService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_generator_service import StoryGeneratorService
    from app.config import settings
    from app.domain.story_package import package_summary
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    service = GameService()
    profiles = {item["slot"]: item for item in ProfileService().ensure_profiles()}
    custom = profiles["custom"]
    out: dict[str, Any] = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "story_generation_model": (
            settings.story_generation_model
            or settings.story_pipeline_model
            or settings.story_draft_model
            or settings.deepseek_model
        ),
        "story_generation_prompt_version": settings.story_generation_prompt_version,
        "host_agent_model": settings.host_agent_model or settings.deepseek_model,
        "host_agent_prompt_version": settings.host_agent_prompt_version,
        "story_prep": {},
        "story_package": {},
        "host_action": {},
    }

    # 1) 故事生成侧：真人主持人房间 + 故事筹备 LLM 助手（真实模型）。
    prep_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=custom["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
            dm_mode=True,
            visibility="public",
        )
    )
    prep_started = time.perf_counter()
    prep = service.story_chat(
        prep_room_id,
        custom["id"],
        [{"role": "user", "content": "增加一个海蚀洞场景，并在开场埋下退潮时间锚。"}],
    )
    prep_elapsed = round(time.perf_counter() - prep_started, 2)
    out["story_prep"] = {
        "room_id": prep_room_id,
        "elapsed_seconds": prep_elapsed,
        "source": prep.get("source"),
        "reply": str(prep.get("reply") or ""),
        "usage": prep.get("usage"),
        "llm_error": prep.get("llm_error", ""),
        "passed": bool(
            prep.get("source") == "llm_story_prep"
            and str(prep.get("reply") or "").strip()
        ),
    }

    # 2) 主持侧：StoryPackage v1 只读输入 + 真实模型开局/行动。
    host_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=custom["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
            dm_mode=False,
            visibility="public",
        )
    )
    start_started = time.perf_counter()
    service.start(host_room_id, profile_id=custom["id"])
    start_elapsed = round(time.perf_counter() - start_started, 2)
    with db_session() as session:
        room = session.get(Room, host_room_id)
        ruleset, pack = service._resolve_room_ruleset(session, room)
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查灯塔的门锁和墙上的划痕。",
            ruleset=ruleset,
            pack=pack,
            phase="plan",
            viewer_profile_id=custom["id"],
        )
    package = dict(context.get("story_package") or {})
    from app.domain.story_package import build_story_package

    with db_session() as session:
        room = session.get(Room, host_room_id)
        full_package = build_story_package(
            room.run_sheet_json or {},
            story_brief=(room.state_json or {}).get("story_brief") or {},
            source=(room.state_json or {}).get("story_source") or "preset",
            generation_meta={
                "prompt_version": settings.story_generation_prompt_version,
                "model": (
                    settings.story_generation_model
                    or settings.story_pipeline_model
                    or settings.story_draft_model
                    or settings.deepseek_model
                ),
            },
        )
    action_started = time.perf_counter()
    action_error = ""
    action_view = None
    try:
        action_view = service.act(
            host_room_id,
            "我检查灯塔的门锁和墙上的划痕，看看有没有人最近来过。",
            profile_id=custom["id"],
        )
    except Exception as exc:  # pragma: no cover - 验收如实记录
        action_error = str(exc)
    action_elapsed = round(time.perf_counter() - action_started, 2)
    narration = ""
    if action_view is not None:
        narrations = [
            str(message.text or "")
            for message in action_view.messages
            if getattr(message, "kind", "") == "narration"
        ]
        if narrations:
            narration = narrations[-1]
    out["story_package"] = {
        "room_id": host_room_id,
        "host_start_elapsed_seconds": start_elapsed,
        "schema_version": package.get("schema_version"),
        "readonly": package.get("readonly"),
        "has_blueprint": bool((package.get("blueprint") or {})),
        "key_nodes": len(package.get("key_nodes") or []),
        "clues": len(package.get("clues") or []),
        "npcs": len(package.get("npcs") or []),
        "endings": len(package.get("endings") or []),
        "scene_cards": len(package.get("scene_cards") or []),
        "full_package": package_summary(full_package),
        "passed": bool(
            package.get("schema_version") == "story_package.v1"
            and package.get("readonly") is True
            and package.get("key_nodes")
            and package.get("endings")
            and package.get("clues")
        ),
    }
    out["host_action"] = {
        "elapsed_seconds": action_elapsed,
        "error": action_error,
        "narration_preview": narration[:260],
        "passed": bool(not action_error and narration.strip()),
    }
    out["passed"] = bool(
        out["story_prep"].get("passed")
        and out["story_package"].get("passed")
        and out["host_action"].get("passed")
    )
    out_path = (
        ROOT
        / "data"
        / "golden"
        / "eval"
        / "story_agent_stage2_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0 if out["passed"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
