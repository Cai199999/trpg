#!/usr/bin/env python3
"""真实模型验收：准备阶段故事梗概消息 + 饰演模式角色 Agent 推荐。"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUTPUT = (
    ROOT / "data" / "golden" / "eval" / "prep_brief_recommendation_20261222.json"
)
from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema

configure_mysql_env()
os.environ["DATABASE_URL"] = os.environ["MYSQL_TEST_URL"]
os.environ["AGENT_WORKER_ENABLED"] = "false"
os.environ["AI_AUTOPLAY_ENABLED"] = "false"
os.environ["TURN_TIMEOUT_ENABLED"] = "false"
os.environ["WORLD_CLOCK_ENABLED"] = "false"
reset_mysql_schema()


def main() -> int:
    from app.application.character_agent_service import CharacterAgentService
    from app.application.character_service import CharacterService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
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
            play_mode="roleplay",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            title="雾港失踪案",
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清灯塔与失踪者的联系",
        )
    )
    view = GameService().get_session(room_id, profile_id=profile["id"])
    chats = [message for message in view.messages if message.kind == "chat"]
    synopsis_message = next(
        (
            message
            for message in chats
            if (message.payload or {}).get("phase") == "prep_synopsis"
        ),
        None,
    )
    form = CharacterService().room_character_form(room_id, profile["id"])
    story_context = form.get("story_context") or {}
    recommendation = CharacterAgentService().recommend_for_room(
        room_id, profile["id"]
    )
    trace = recommendation.get("trace") or {}
    report = {
        "model": {
            "character_agent_model": settings.character_agent_model
            or settings.deepseek_model,
            "provider": settings.llm_provider,
        },
        "room_id": room_id,
        "prep_synopsis": {
            "present": synopsis_message is not None,
            "role": synopsis_message.role if synopsis_message else "",
            "phase": (
                (synopsis_message.payload or {}).get("phase")
                if synopsis_message
                else ""
            ),
            "preview": synopsis_message.text[:320] if synopsis_message else "",
        },
        "story_context": {
            "present": bool(story_context),
            "title": story_context.get("title", ""),
            "protagonist_occupation": (
                story_context.get("protagonist") or {}
            ).get("occupation", ""),
            "recommended_roles": story_context.get("recommended_roles") or [],
            "has_gm_truth": "gm_truth" in json.dumps(story_context, ensure_ascii=False),
            "has_hidden_identity": "hidden_identity"
            in json.dumps(story_context, ensure_ascii=False),
        },
        "character_recommendation": {
            "recommended": bool(recommendation.get("recommended")),
            "source": trace.get("source", ""),
            "trace_present": bool(trace),
            "reply": str(recommendation.get("reply") or "")[:900],
            "sheet_name": str((recommendation.get("sheet") or {}).get("name") or ""),
            "sheet_occupation": str(
                (recommendation.get("sheet") or {}).get("occupation") or ""
            ),
            "story_premise_mentioned": str(
                story_context.get("premise") or ""
            )[:12]
            in str(recommendation.get("reply") or ""),
        },
    }
    report["passed"] = bool(
        report["prep_synopsis"]["present"]
        and report["prep_synopsis"]["phase"] == "prep_synopsis"
        and report["story_context"]["present"]
        and report["story_context"]["recommended_roles"]
        and not report["story_context"]["has_gm_truth"]
        and not report["story_context"]["has_hidden_identity"]
        and report["character_recommendation"]["recommended"]
        and report["character_recommendation"]["source"]
        not in {"mock", "fallback_to_mock", ""}
        and report["character_recommendation"]["reply"]
        and report["character_recommendation"]["sheet_occupation"]
    )
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
