#!/usr/bin/env python3
"""P1 真实模型验收：分层生成新房间 + 真实 LLM 深度评审 + 反馈/协同采样。"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

TARGET_CODES: dict[str, tuple[str, ...]] = {
    "duplicate_npc_function": ("duplicate_npc_function",),
    "antagonist_absent": ("antagonist_absent",),
    "protagonist_stake_missing": (
        "protagonist_stake_missing",
        "protagonist_stake_not_in_scene_brief",
    ),
    "prop_provenance_gap": ("prop_provenance_gap",),
    "owner_unclear": ("owner_unclear", "notebook_owner_unclear"),
    "payoff_without_setup": (
        "payoff_without_setup",
        "reveal_before_plant",
    ),
    "tide_phase_ambiguity": (
        "tide_phase_ambiguity",
        "timeline.anchors_missing",
        "timeline.anchor_conflict",
        "timeline.anchor_numeric_mismatch",
    ),
    "info_overload_per_scene": ("info_overload_per_scene",),
}


def _target_hits(codes: list[str]) -> dict[str, list[str]]:
    hits: dict[str, list[str]] = {}
    for category, prefixes in TARGET_CODES.items():
        matched = sorted(
            {
                code
                for code in codes
                if any(prefix in code for prefix in prefixes)
            }
        )
        if matched:
            hits[category] = matched
    return hits


def _real_llm_review_call(payload: dict) -> dict:
    import httpx

    from app.config import settings

    body = {
        "model": settings.deepseek_model,
        "temperature": 0.2,
        # deepseek-flash 会先消耗 reasoning tokens，评审必须留足 8192。
        "max_tokens": 16384,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是跑团故事评审。只输出 JSON，不要 Markdown；"
                    "只指出可操作的深度/一致性/风格问题，不改写事实。"
                ),
            },
            {
                "role": "user",
                "content": json.dumps(payload, ensure_ascii=False),
            },
        ],
    }
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=180.0) as client:
        response = client.post(
            f"{settings.deepseek_base_url.rstrip('/')}/chat/completions",
            json=body,
            headers=headers,
        )
        response.raise_for_status()
        choice = response.json()["choices"][0]
        content = str(choice["message"].get("content") or "").strip()
    if not content:
        raise RuntimeError("真实 LLM 评审未返回正文（可能只产生 reasoning tokens）")
    start = content.find("{")
    end = content.rfind("}")
    if start < 0 or end <= start:
        raise RuntimeError(f"真实 LLM 评审未返回 JSON：{content[:120]}")
    parsed = json.loads(content[start : end + 1])
    if not isinstance(parsed, dict):
        raise RuntimeError("真实 LLM 评审输出不是 JSON 对象")
    return parsed


def main() -> int:
    from app.application.context_service import ContextService
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_review_service import StoryReviewService
    from app.config import settings
    from app.domain.story_depth import (
        story_depth_report,
        story_quality_issues,
    )
    from app.domain.story_flywheel import (
        summarize_collaboration,
        summarize_agent_flywheels,
    )
    from app.domain.story_planning import story_planning_report
    from app.infrastructure.db.models import Room
    from app.infrastructure.db.session import db_session, init_db

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    if not settings.story_pipeline_llm_enabled:
        print("必须设置 STORY_PIPELINE_LLM_ENABLED=true 以验证真实模型分层故事生成")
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
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            # 30 分钟短局默认走确定性 fallback；验收显式选择分层 LLM。
            story_pipeline_llm=True,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    started = time.perf_counter()
    service.start(room_id, profile_id=profile["id"])
    start_elapsed = round(time.perf_counter() - started, 2)
    with db_session() as session:
        room = session.get(Room, room_id)
        sheet = copy.deepcopy(room.run_sheet_json or {})
        blueprint = copy.deepcopy(sheet.get("blueprint") or {})
        context = ContextService(service.repo).build(
            session,
            room,
            "action",
            "我检查现场",
            viewer_profile_id=profile["id"],
        )
    deterministic_issues = [
        {
            "code": item.get("code"),
            "severity": item.get("severity"),
            "detail": item.get("detail"),
        }
        for item in (sheet.get("story_review") or {}).get("issues") or []
    ]
    quality_issues = [
        {
            "code": item.get("code"),
            "severity": item.get("severity"),
            "detail": item.get("detail"),
        }
        for item in story_quality_issues(sheet)
    ]
    llm_review = StoryReviewService().review_story(
        copy.deepcopy(sheet), llm_call=_real_llm_review_call, use_llm=True
    )
    llm_issues = [
        {
            "code": item.get("code"),
            "severity": item.get("severity"),
            "detail": item.get("detail"),
        }
        for item in llm_review.get("issues") or []
        if str(item.get("code") or "").startswith("llm.")
    ]
    all_det_codes = [
        str(item["code"])
        for item in deterministic_issues + quality_issues
    ]
    llm_codes = [str(item["code"]) for item in llm_issues]

    # 真实模型行动 1 回合，验证新协同采样链路。
    action_error = ""
    try:
        service.act(
            room_id,
            f"我检查「{sheet['key_nodes'][0]['title']}」现场留下的痕迹，并询问知情者",
            profile_id=profile["id"],
        )
    except Exception as exc:  # pragma: no cover - 验收脚本如实记录
        action_error = str(exc)
    events = service.get_events(room_id)
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
    feedback = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="kp_agent",
        message_id="p1-acceptance-msg",
        rating="down",
        comment="时间线与现场线索不一致",
        reason_tags=["factual_error", "npc_inconsistent"],
    )
    feedback_rows = service.list_feedback(room_id, profile["id"])
    collaboration = summarize_collaboration(events, state, feedback_rows)
    agent_scorecards = summarize_agent_flywheels(collaboration, {})

    out = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "title": sheet.get("title"),
        "story_pipeline_llm_enabled": settings.story_pipeline_llm_enabled,
        "start_elapsed_seconds": start_elapsed,
        "pipeline_trace": [
            {
                "stage": item.get("stage"),
                "status": item.get("status"),
                "attempts": item.get("attempts"),
                "elapsed_ms": item.get("elapsed_ms"),
                "model": item.get("model"),
            }
            for item in (blueprint.get("pipeline_trace") or [])
        ],
        "story_depth": story_depth_report(sheet),
        "story_planning": story_planning_report(sheet),
        "deterministic_review": {
            "ok": (sheet.get("story_review") or {}).get("ok"),
            "error_count": (sheet.get("story_review") or {}).get("error_count"),
            "warning_count": (sheet.get("story_review") or {}).get("warning_count"),
            "issues": deterministic_issues,
        },
        "quality_issues": quality_issues,
        "llm_review": {
            "used": llm_review.get("llm_review_used"),
            "status": llm_review.get("llm_review_status"),
            "error_count": llm_review.get("error_count"),
            "warning_count": llm_review.get("warning_count"),
            "issues": llm_issues,
            "rubric": llm_review.get("rubric"),
        },
        "eight_gap_hits": {
            "deterministic": _target_hits(all_det_codes),
            "llm_review": _target_hits(llm_codes),
        },
        "context_depth": {
            "protagonist_profile": (context.get("story_bible") or {}).get(
                "protagonist_profile"
            ),
            "current_scene_goal": (
                ((context.get("world") or {}).get("current_node") or {}).get(
                    "scene_card"
                )
                or {}
            ).get("scene_goal"),
            "protagonist_stakes_in_scene": (
                ((context.get("world") or {}).get("current_node") or {}).get(
                    "scene_card"
                )
                or {}
            ).get("protagonist_stakes"),
        },
        "action_error": action_error,
        "collaboration": {
            "ask_player": collaboration.get("ask_player"),
            "story_collaboration": collaboration.get("story_collaboration"),
            "player_collaboration": collaboration.get("player_collaboration"),
            "terminal_wait": collaboration.get("terminal_wait"),
            "turn_taking": collaboration.get("turn_taking"),
            "ai_proposal_followups": collaboration.get("ai_proposal_followups"),
            "feedback_reasons": (collaboration.get("feedback") or {}).get("by_reason"),
            "feedback_by_agent": (collaboration.get("feedback") or {}).get("by_agent"),
        },
        "agent_scorecards": {
            agent_type: {
                "score": card.get("score"),
                "penalties": card.get("penalties"),
                "rewards": card.get("rewards"),
            }
            for agent_type, card in agent_scorecards.items()
        },
        "feedback_roundtrip": {
            "submitted_reason_tags": feedback.get("reason_tags"),
            "stored_note": feedback.get("note"),
            "listed_reason_tags": next(
                (
                    row.get("reason_tags")
                    for row in feedback_rows
                    if row.get("target_id") == "agent:kp_agent:p1-acceptance-msg"
                ),
                None,
            ),
        },
    }
    out_path = (
        ROOT / "data" / "golden" / "eval" / "p1_quality_acceptance_20261217.json"
    )
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    # 真实 LLM 评审失败时不得静默以确定性结果充当验收通过。
    return 0 if llm_review.get("llm_review_used") else 3


if __name__ == "__main__":
    raise SystemExit(main())
