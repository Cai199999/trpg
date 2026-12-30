#!/usr/bin/env python3
"""异步故事标题 Agent 真实模型验收：未填标题时先占位进入，后台生成标题。"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUTPUT = ROOT / "data" / "golden" / "eval" / "title_agent_acceptance_20261222.json"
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
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.title_agent_service import (
        TITLE_PLACEHOLDER,
        TitleAgentService,
    )
    import copy

    from app.config import settings
    from app.infrastructure.content.loader import ContentPackLoader
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    init_db()
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    TitleAgentService.clear()
    # 1) 未填写标题：先以占位标题返回，后台异步生成。
    started_at = time.perf_counter()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="海雾里的小岛灯塔播报着十年前的船名，调查者要查清航道事故",
            character={
                "source": "inline",
                "sheet": copy.deepcopy(
                    ContentPackLoader()
                    .get("custom_lighthouse")
                    .pregen("reporter")
                    .sheet
                ),
            },
        )
    )
    create_elapsed = round(time.perf_counter() - started_at, 2)
    with db_session() as session:
        room = session.get(Room, room_id)
        immediate = {
            "title": room.title,
            "title_status": room.state_json.get("title_status"),
            "title_source": room.state_json.get("title_source"),
        }
    title_state = TitleAgentService.wait(room_id, timeout=90)
    with db_session() as session:
        room = session.get(Room, room_id)
        final = {
            "title": room.title,
            "title_status": room.state_json.get("title_status"),
            "title_source": room.state_json.get("title_source"),
            "title_agent_model": room.state_json.get("title_agent_model"),
            "run_sheet_title": (room.run_sheet_json or {}).get("title"),
            "outline_premise": str((room.run_sheet_json or {}).get("premise") or "")[:200],
            "outline_beats": list((room.run_sheet_json or {}).get("beats") or [])[:5],
        }

    # 2) 用户填写标题：不调度命名 Agent。
    user_room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            title="我的测试标题",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            character={
                "source": "inline",
                "sheet": copy.deepcopy(
                    ContentPackLoader()
                    .get("custom_lighthouse")
                    .pregen("reporter")
                    .sheet
                ),
            },
        )
    )
    with db_session() as session:
        user_room = session.get(Room, user_room_id)
        user_title = {
            "title": user_room.title,
            "title_status": user_room.state_json.get("title_status"),
            "title_source": user_room.state_json.get("title_source"),
        }
    passed = (
        immediate["title"] == TITLE_PLACEHOLDER
        and immediate["title_status"] == "pending"
        and title_state is not None
        and title_state.get("status") == "done"
        and final["title"] not in {TITLE_PLACEHOLDER, "", "草稿标题"}
        and final["title_status"] == "generated"
        and final["title_source"] == "title_agent"
        and user_title["title"] == "我的测试标题"
        and user_title["title_status"] == "fixed"
    )
    report = {
        "model": settings.title_agent_model
        or settings.story_draft_model
        or settings.deepseek_model,
        "room_id": room_id,
        "create_elapsed_seconds": create_elapsed,
        "immediate": immediate,
        "title_agent": title_state,
        "final": final,
        "user_title_case": user_title,
        "passed": passed,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"report: {OUTPUT}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
