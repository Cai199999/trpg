#!/usr/bin/env python3
"""阶段 4 真实验收：host_agent 反馈迁移 + 拆分飞轮默认报表。

场景（真实 deepseek-flash）：
1. 新生成故事房间（custom_d100）开局并完成一回合行动；
2. 对主持叙事提交默认反馈（应落 agent:host_agent:*）；
3. 旧客户端 kp_agent 别名提交同一/另一条消息（应归一为 host_agent，且可别名读取）；
4. 汇总该真实房间生成拆分飞轮指标与默认 Markdown 报告（含拆分飞轮小节与反馈率）。
"""

from __future__ import annotations

import copy
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> int:
    from sqlalchemy import select

    from app.api.schemas import AgentMessageFeedbackRequest
    from app.application.flywheel_service import aggregate, report_markdown, summarize_room
    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.application.story_eval_service import room_report
    from app.config import settings
    from app.domain.story_flywheel import summarize_agent_feedback
    from app.infrastructure.db.models import Feedback, Room, TurnSnapshot
    from app.infrastructure.db.session import db_session, init_db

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
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    service = GameService()
    started = time.perf_counter()
    start_view = service.start(room_id, profile_id=profile["id"])
    start_elapsed = round(time.perf_counter() - started, 2)
    action = "我检查旧码头栈桥上的绳索和潮水留下的痕迹。"
    action_started = time.perf_counter()
    action_error = ""
    action_view = None
    try:
        action_view = service.act(room_id, action, profile_id=profile["id"])
    except Exception as exc:  # pragma: no cover - 验收如实记录
        action_error = str(exc)
    action_elapsed = round(time.perf_counter() - action_started, 2)
    narrations = [
        message
        for message in (action_view.messages if action_view else [])
        if getattr(message, "kind", "") == "narration"
    ]
    latest = narrations[-1] if narrations else None
    narration_text = str(latest.text or "") if latest else ""
    message_id = str(latest.id) if latest else "missing"

    schema_payload = AgentMessageFeedbackRequest(
        profile_id=profile["id"], room_id=room_id, message_id=message_id, rating="up"
    )
    feedback_host = service.submit_agent_message_feedback(
        profile_id=schema_payload.profile_id,
        room_id=schema_payload.room_id,
        agent_type=schema_payload.agent_type,
        message_id=schema_payload.message_id,
        rating=schema_payload.rating,
        reason_tags=["helpful"],
    )
    # 旧客户端别名提交：写入前应归一为 host_agent。
    feedback_legacy = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="kp_agent",
        message_id="legacy-kp-alias-1",
        rating="up",
    )
    with db_session() as session:
        room = session.get(Room, room_id)
        state = dict(room.state_json or {})
        run_sheet = dict(room.run_sheet_json or {})
        events = service.repo.list_events(session, room_id)
        snapshots = [
            dict(row.payload_json or {})
            for row in session.scalars(
                select(TurnSnapshot)
                .where(TurnSnapshot.room_id == room_id)
                .order_by(TurnSnapshot.id)
            ).all()
        ]
        feedback_rows_db = list(
            session.scalars(select(Feedback).where(Feedback.room_id == room_id)).all()
        )
    feedback_rows = [
        {
            "target_type": row.target_type,
            "target_id": row.target_id,
            "dimension": row.dimension,
            "score": row.score,
            "comment": row.comment,
        }
        for row in feedback_rows_db
    ]
    agent_feedback = summarize_agent_feedback(feedback_rows)
    report = room_report(room_id)
    metrics = summarize_room(
        report,
        snapshots=snapshots,
        events=events,
        state=state,
        run_sheet=run_sheet,
        feedback_rows=feedback_rows,
        duration_min=30,
    )
    summary = aggregate([metrics])
    markdown = report_markdown(
        {
            "scenarios": ["generated_story"],
            "provider": settings.llm_provider,
            "model": settings.deepseek_model,
            "leaks": 0,
            "summary": summary,
        }
    )
    split = summary.get("flywheel_split") or {}
    out: dict[str, Any] = {
        "model": settings.deepseek_model,
        "provider": settings.llm_provider,
        "database_url": os.environ.get("DATABASE_URL", ""),
        "room_id": room_id,
        "start_elapsed_seconds": start_elapsed,
        "opening_preview": str(
            start_view.messages[-1].text if start_view.messages else ""
        )[:200],
        "action": action,
        "action_elapsed_seconds": action_elapsed,
        "action_error": action_error,
        "action_narration_preview": narration_text[:260],
        "feedback_host": {
            "agent_type": feedback_host.get("agent_type"),
            "target_id": feedback_host.get("target_id"),
        },
        "feedback_legacy_alias": {
            "agent_type": feedback_legacy.get("agent_type"),
            "target_id": feedback_legacy.get("target_id"),
        },
        "agent_feedback_summary": {
            "total": agent_feedback.get("total"),
            "host_agent": (agent_feedback.get("by_agent") or {}).get("host_agent"),
            "kp_agent_alias": (agent_feedback.get("by_agent") or {}).get("kp_agent"),
            "canonical_host_agent": (
                agent_feedback.get("canonical_by_agent") or {}
            ).get("host_agent"),
        },
        "split_flywheel": {
            "story_score": (split.get("story_agent") or {}).get("score"),
            "host_score": (split.get("host_agent") or {}).get("score"),
            "story_hard_pass": (
                ((split.get("story_agent") or {}).get("hard_pass") or {}).get("passed")
            ),
            "host_hard_pass": (
                ((split.get("host_agent") or {}).get("hard_pass") or {}).get("passed")
            ),
        },
        "report_has_split_section": "## 拆分飞轮" in markdown,
        "report_has_host_feedback": "反馈有帮助率" in markdown,
        "report_markdown_preview": markdown[:600],
    }
    out["passed"] = bool(
        not action_error
        and narration_text.strip()
        and feedback_host.get("agent_type") == "host_agent"
        and str(feedback_host.get("target_id") or "").startswith("agent:host_agent:")
        and feedback_legacy.get("agent_type") == "host_agent"
        and str(feedback_legacy.get("target_id") or "").startswith("agent:host_agent:")
        and (agent_feedback.get("by_agent") or {}).get("host_agent", {}).get("total") == 2
        and (agent_feedback.get("by_agent") or {}).get("kp_agent", {}).get("total") == 2
        and out["split_flywheel"]["story_score"] is not None
        and out["split_flywheel"]["host_score"] is not None
        and out["report_has_split_section"]
    )
    out_path = (
        ROOT
        / "data"
        / "golden"
        / "eval"
        / "story_agent_stage4_acceptance_20261221.json"
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    print(f"[saved] {out_path}")
    return 0 if out["passed"] else 5


if __name__ == "__main__":
    raise SystemExit(main())
