#!/usr/bin/env python3
"""P1-3 Prompt 版本/hash、上下文隐藏信息契约真实模型验收（deepseek-flash）。

覆盖调查模式与饰演模式（人类 KP + AI 辅助）各 1 个生成式新房间：
- 真实模型故事生成（story_draft）与对局行动（gm:plan / gm:narrate）；
- 记录每次调用的 Prompt 模板版本/hash、prompt_hash、agent/phase/model/budget；
- 隐藏角色私有字段（背景/暗线/钩子）在序列化前不进入模型 payload 或房间故事；
  可见角色信息（姓名/职业）正常进入上下文；
- 质量中台 Prompt 注册表与 prompt-usage 归因接口可查询。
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

os.environ.setdefault("AGENT_WORKER_ENABLED", "false")
os.environ.setdefault("AI_AUTOPLAY_ENABLED", "false")
os.environ.setdefault("TURN_TIMEOUT_ENABLED", "false")
os.environ.setdefault("WORLD_CLOCK_ENABLED", "false")
os.environ.setdefault("NARRATIVE_QUALITY_WORKER_ENABLED", "false")
os.environ.setdefault("NARRATIVE_REGRESSION_WORKER_ENABLED", "false")
os.environ.setdefault("ANALYTICS_ENABLED", "false")
os.environ.setdefault("RETRIEVAL_VECTOR_ENABLED", "false")
os.environ.setdefault("TITLE_AGENT_LLM_ENABLED", "false")
os.environ.setdefault("STORY_MEMORY_LLM_ENABLED", "false")
os.environ.setdefault("STORY_CHAIN_QUALITY_LLM_ENABLED", "false")

from scripts.acceptance_db import configure_mysql_env, reset_mysql_schema  # noqa: E402

configure_mysql_env()
OUTPUT = (
    ROOT / "data" / "golden" / "eval" / "prompt_contract_acceptance_20261230.json"
)

HIDDEN_VALUES = {
    "background": "机密背景哨兵K7LM：旧灯塔事故真相",
    "secret_line": "机密暗线哨兵Z9QX：我曾在灯塔下埋了一个人",
    "important_person": "机密人物哨兵P3RT：失踪的哥哥",
    "meaningful_place": "机密地点哨兵M8VW：潮汐灯塔地基",
    "precious_item": "机密物品哨兵Q5NY：哥哥的怀表",
}
VISIBLE_NAME = "林默验收"
VISIBLE_OCCUPATION = "海事调查员"


def _write(report: dict[str, Any]) -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _inline_sheet() -> dict[str, Any]:
    from app.infrastructure.content.loader import ContentPackLoader

    sheet = copy.deepcopy(
        ContentPackLoader().get("custom_lighthouse").pregen("reporter").sheet
    )
    sheet["name"] = VISIBLE_NAME
    sheet["occupation"] = VISIBLE_OCCUPATION
    sheet.update(HIDDEN_VALUES)
    return {"source": "inline", "sheet": sheet}


def _hidden_leaked(text: str) -> list[str]:
    return [value for value in HIDDEN_VALUES.values() if value in str(text or "")]


class RecordingLLM:
    """记录 GameService 传给真实 LLM 的上下文，并转发真实调用。"""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    def _capture(self, context: dict[str, Any]) -> None:
        from app.infrastructure.llm.openai_compat import (
            _user_context,
            build_system_prompt,
        )

        system = build_system_prompt(context)
        user = json.dumps(_user_context(context), ensure_ascii=False)
        self.calls.append(
            {
                "phase": str(context.get("phase") or ""),
                "play_mode": str(context.get("play_mode") or ""),
                "character_visibility": str(
                    context.get("character_visibility") or ""
                ),
                "system": system,
                "user": user,
                "context_meta": dict(context.get("context_meta") or {}),
            }
        )

    def respond(self, context: dict[str, Any]):
        self._capture(context)
        return self.inner.respond(context)

    def respond_stream(self, context: dict[str, Any], on_delta):
        self._capture(context)
        return self.inner.respond_stream(context, on_delta)


def _ensure_second_profile() -> int:
    from sqlalchemy import select

    from app.infrastructure.db.models import Profile
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        user = GameRepository().get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(
                Profile.user_id == user.id, Profile.slot == "accept_prompt_p2"
            )
        )
        if profile is None:
            profile = Profile(
                user_id=user.id,
                slot="accept_prompt_p2",
                family="custom",
                display_name="验收玩家二",
                preferences_json={},
                status="active",
            )
            session.add(profile)
            session.flush()
        return int(profile.id)


def _prompt_meta_complete(meta: dict[str, Any], *, room_attempt: str = "") -> bool:
    return (
        bool(meta.get("template_id"))
        and bool(meta.get("template_version"))
        and len(str(meta.get("template_hash") or "")) == 64
        and len(str(meta.get("prompt_hash") or "")) == 64
        and bool(meta.get("agent"))
        and bool(meta.get("phase"))
        and bool(meta.get("model"))
        and int((meta.get("budget") or {}).get("max_tokens") or 0) > 0
    )


def _usage_records_for_room(
    room_id: int, purpose_prefix: str = ""
) -> list[dict[str, Any]]:
    from app.application.llm_usage_service import list_llm_usage_records

    rows = list_llm_usage_records(limit=500)
    return [
        item
        for item in rows
        if int(item.get("room_id") or 0) == int(room_id)
        and (
            not purpose_prefix
            or str(item.get("purpose") or "").startswith(purpose_prefix)
        )
    ]


def _room_story_text(service: Any, room_id: int) -> str:
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        run_sheet = dict(room.run_sheet_json or {}) if room else {}
    events = service.get_events(room_id)
    return "\n".join(
        [
            str(run_sheet.get("title") or ""),
            str(run_sheet.get("premise") or ""),
            str(run_sheet.get("opening") or ""),
            json.dumps(events, ensure_ascii=False),
        ]
    )


def main() -> int:
    from app.application.game_service import GameService
    from app.application.llm_usage_service import prompt_usage_summary
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.config import settings
    from app.domain.prompt_registry import list_prompt_templates
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.repository import GameRepository
    from app.infrastructure.db.session import db_session
    from app.infrastructure.llm.factory import get_llm_client

    report: dict[str, Any] = {
        "schema_version": "prompt_contract_acceptance.v1",
        "work_item": "P1-3 Prompt/Context 统一版本与契约测试",
        "output": str(OUTPUT),
    }
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        report.update(
            {
                "passed": False,
                "error": "真实模型未配置（LLM_PROVIDER=mock 或缺少 DEEPSEEK_API_KEY），拒绝验收",
            }
        )
        _write(report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 2
    model = settings.deepseek_model
    report.update({"model": model, "provider": settings.llm_provider})
    try:
        reset_mysql_schema()
        settings.story_pipeline_llm_enabled = False
        settings.action_option_agent_enabled = False
        settings.world_change_audit_enabled = False
        profiles = {
            item["slot"]: item for item in ProfileService().ensure_profiles()
        }
        profile = profiles["custom"]
        player_id = _ensure_second_profile()
        sheet = _inline_sheet()
        adventure = "潮水涨满前的旧码头连续有人失踪，调查者必须查清真相"

        # ---------------- 调查模式：生成式新房间 ----------------
        inv_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                play_mode="investigation",
                tags=["ocean", "investigation", "dark"],
                time_target_min=30,
                adventure=adventure,
                character=sheet,
            )
        )
        inv_recorder = RecordingLLM(get_llm_client())
        inv_service = GameService(llm=inv_recorder)
        inv_service.start(inv_room, profile_id=profile["id"])
        inv_service.act(
            inv_room,
            "我检查灯塔控制室里的潮汐记录与无线电设备。",
            profile_id=profile["id"],
        )
        inv_result = _scenario_report(
            inv_room,
            inv_service,
            inv_recorder,
            player_id=profile["id"],
        )

        # ---------------- 饰演模式：人类 KP + AI 辅助生成式房间 ----------------
        rp_room = RoomService().create_room(
            RoomCreateSpec(
                profile_id=profile["id"],
                ruleset_id="custom_d100",
                content_pack_id="custom_lighthouse",
                story_source="generated",
                play_mode="roleplay",
                tags=["ocean", "investigation", "dark"],
                time_target_min=30,
                adventure="海雾笼罩的旧灯塔每到午夜都会亮起不属于守塔人的灯，调查者要查清真相",
                dm_mode=True,
                visibility="public",
                character=None,
            )
        )
        rp_recorder = RecordingLLM(get_llm_client())
        rp_service = GameService(llm=rp_recorder)
        brief = rp_service.story_chat(rp_room, profile["id"], [])["brief"]
        rp_service.publish_gm_room(rp_room, profile["id"], brief)
        RoomService().join_room(rp_room, player_id, None)
        RoomService().set_room_character(rp_room, player_id, sheet)
        with db_session() as session:
            member = GameRepository().get_member_by_profile(
                session, rp_room, player_id
            )
            member_id = int(member.id)
        rp_service.decide_member_character(
            rp_room, profile["id"], member_id, approve=True
        )
        RoomService().set_ready(rp_room, player_id, True)
        rp_service.start(rp_room, profile_id=profile["id"])
        rp_service.act(
            rp_room,
            "我检查大厅里的旧钟和墙上的家族画像，留意有没有被改动过的痕迹。",
            profile_id=player_id,
        )
        rp_result = _scenario_report(
            rp_room,
            rp_service,
            rp_recorder,
            player_id=player_id,
        )

        templates = list_prompt_templates()
        registry_ok = any(
            item["template_id"] == "host_agent.system"
            and len(item["hash"]) == 64
            for item in templates
        ) and any(
            item["template_id"] == "story_generation.draft"
            and len(item["hash"]) == 64
            for item in templates
        )
        usage_inv = prompt_usage_summary(room_id=inv_room, limit=500)
        usage_rp = prompt_usage_summary(room_id=rp_room, limit=500)
        story_usage = prompt_usage_summary(purpose="story_draft", limit=500)
        usage_ok = (
            usage_inv["summary"]["records"] >= 1
            and usage_rp["summary"]["records"] >= 1
            and story_usage["summary"]["records"] >= 2
            and any(
                key.startswith("host_agent.system@v1#")
                for key in usage_inv["by_template"]
            )
            and any(
                key.startswith("host_agent.system@v1#")
                for key in usage_rp["by_template"]
            )
            and any(
                key.startswith("story_generation.draft@v1#")
                for key in story_usage["by_template"]
            )
            and all(
                _prompt_meta_complete(item)
                for item in usage_inv["records"] + usage_rp["records"]
            )
        )

        checks = {
            "model_real": settings.llm_provider != "mock"
            and bool(settings.deepseek_api_key)
            and model == "deepseek-flash",
            "prompt_registry_versions_hashes": registry_ok,
            "investigation_story_real_and_clean": inv_result[
                "story_generated_real"
            ]
            and inv_result["story_hidden_leaks"] == [],
            "investigation_hidden_not_in_prompt": inv_result["hidden_leaks"]
            == [],
            "investigation_visible_info_present": inv_result[
                "visible_info_present"
            ],
            "investigation_game_prompt_metadata": inv_result[
                "host_prompt_meta_complete"
            ]
            and inv_result["host_calls"] >= 2,
            "investigation_visibility_hidden": inv_result[
                "visibility_hidden"
            ],
            "roleplay_story_real_and_clean": rp_result[
                "story_generated_real"
            ]
            and rp_result["story_hidden_leaks"] == [],
            "roleplay_hidden_not_in_prompt": rp_result["hidden_leaks"] == [],
            "roleplay_visible_info_present": rp_result["visible_info_present"],
            "roleplay_game_prompt_metadata": rp_result[
                "host_prompt_meta_complete"
            ]
            and rp_result["host_calls"] >= 2,
            "roleplay_visibility_hidden": rp_result["visibility_hidden"],
            "prompt_usage_attribution": usage_ok,
        }
        report.update(
            {
                "passed": all(checks.values()),
                "checks": checks,
                "scenarios": {
                    "investigation": inv_result,
                    "roleplay": rp_result,
                },
                "prompt_registry": templates,
                "prompt_usage": {
                    "investigation": usage_inv["summary"],
                    "roleplay": usage_rp["summary"],
                    "story_draft": story_usage["summary"],
                    "by_template": {
                        **{
                            f"inv:{key}": value
                            for key, value in usage_inv["by_template"].items()
                        },
                        **{
                            f"rp:{key}": value
                            for key, value in usage_rp["by_template"].items()
                        },
                    },
                    "sample_records": {
                        "investigation": usage_inv["records"][:6],
                        "roleplay": usage_rp["records"][:6],
                    },
                },
            }
        )
    except Exception as exc:  # noqa: BLE001
        import traceback

        report.update(
            {
                "passed": False,
                "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                "traceback": traceback.format_exc()[-3000:],
            }
        )
    _write(report)
    print(
        json.dumps(
            {
                "passed": report.get("passed"),
                "checks": report.get("checks"),
                "error": report.get("error"),
                "output": str(OUTPUT),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0 if report.get("passed") else 1


def _scenario_report(
    room_id: int,
    service: Any,
    recorder: RecordingLLM,
    *,
    player_id: int,
) -> dict[str, Any]:
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session

    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        run_sheet = dict(room.run_sheet_json or {})
        draft_source = str(run_sheet.get("draft_source") or "")
        draft_model = str(run_sheet.get("draft_model") or "")
    story_text = _room_story_text(service, room_id)
    story_hidden_leaks = _hidden_leaked(story_text)
    captured_text = "\n".join(
        f"{call['system']}\n{call['user']}" for call in recorder.calls
    )
    hidden_leaks = _hidden_leaked(captured_text)
    visible_present = any(
        VISIBLE_NAME in call["user"] or VISIBLE_OCCUPATION in call["user"]
        for call in recorder.calls
    )
    scenario_play_mode = str(state.get("play_mode") or run_sheet.get("play_mode") or "")
    from app.application.llm_usage_service import list_llm_usage_records

    all_usage = list_llm_usage_records(limit=500)
    host_records = [
        item
        for item in all_usage
        if int(item.get("room_id") or 0) == int(room_id)
        and str(item.get("purpose") or "").startswith("gm:")
    ]
    story_records = [
        item
        for item in all_usage
        if str(item.get("purpose") or "") == "story_draft"
        and str((item.get("metadata") or {}).get("play_mode") or "")
        == scenario_play_mode
    ]
    game_calls = [
        call
        for call in recorder.calls
        if call["phase"] in {"plan", "narrate", "start", "ending"}
    ]
    host_meta_complete = bool(host_records) and all(
        _prompt_meta_complete(dict(item.get("metadata") or {}))
        for item in host_records
    ) and any(
        dict(item.get("metadata") or {}).get("template_id") == "host_agent.system"
        for item in host_records
    )
    story_meta_complete = bool(story_records) and all(
        _prompt_meta_complete(dict(item.get("metadata") or {}))
        and dict(item.get("metadata") or {}).get("template_id")
        == "story_generation.draft"
        for item in story_records
    )
    visibility_hidden = bool(game_calls) and all(
        call["character_visibility"] == "hidden" for call in game_calls
    )
    story_model = str(story_records[0].get("model") or "") if story_records else ""
    story_generated_real = story_meta_complete and any(
        "deepseek-flash" in str(item.get("model") or "")
        for item in story_records
    )
    return {
        "room_id": room_id,
        "player_profile_id": player_id,
        "play_mode": state.get("play_mode"),
        "draft_source": draft_source or ("llm" if story_generated_real else ""),
        "draft_model": draft_model or story_model,
        "story_generated_real": story_generated_real,
        "story_hidden_leaks": story_hidden_leaks,
        "hidden_leaks": hidden_leaks,
        "visible_info_present": visible_present,
        "visibility_hidden": visibility_hidden,
        "host_calls": len(recorder.calls),
        "host_call_phases": [call["phase"] for call in recorder.calls],
        "host_prompt_meta_complete": host_meta_complete,
        "story_prompt_meta_complete": story_meta_complete,
        "host_prompt_records": [
            {
                "purpose": item.get("purpose"),
                "template_id": (item.get("metadata") or {}).get("template_id"),
                "template_version": (item.get("metadata") or {}).get(
                    "template_version"
                ),
                "template_hash": (item.get("metadata") or {}).get("template_hash"),
                "prompt_hash": (item.get("metadata") or {}).get("prompt_hash"),
                "agent": (item.get("metadata") or {}).get("agent"),
                "phase": (item.get("metadata") or {}).get("phase"),
                "model": item.get("model"),
                "budget": (item.get("metadata") or {}).get("budget"),
                "total_tokens": item.get("total_tokens"),
            }
            for item in host_records[:8]
        ],
        "story_prompt_records": [
            {
                "purpose": item.get("purpose"),
                "template_id": (item.get("metadata") or {}).get("template_id"),
                "template_version": (item.get("metadata") or {}).get(
                    "template_version"
                ),
                "template_hash": (item.get("metadata") or {}).get("template_hash"),
                "prompt_hash": (item.get("metadata") or {}).get("prompt_hash"),
                "agent": (item.get("metadata") or {}).get("agent"),
                "phase": (item.get("metadata") or {}).get("phase"),
                "model": item.get("model"),
                "budget": (item.get("metadata") or {}).get("budget"),
                "total_tokens": item.get("total_tokens"),
            }
            for item in story_records[:4]
        ],
        "current_node_id": state.get("current_node_id"),
        "clues": list(state.get("clues") or []),
    }


if __name__ == "__main__":
    raise SystemExit(main())
