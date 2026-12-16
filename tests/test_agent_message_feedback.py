"""单条 Agent 输出反馈：赞/踩写入、按 Agent 类型归因与静态界面契约。"""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import select

from app.application.game_service import GameService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.domain.errors import GameError
from app.infrastructure.db.models import Feedback
from app.infrastructure.db.session import db_session


def _profile() -> dict:
    return next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )


def _room() -> tuple[int, dict]:
    profile = _profile()
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            module_id="lighthouse_30",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_agent_message_feedback_up_down_updates_and_splits_agent_types() -> None:
    room_id, profile = _room()
    service = GameService()
    up = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="kp_agent",
        message_id="msg-42",
        rating="up",
    )
    assert up["recorded"] is True
    assert up["target_type"] == "message"
    assert up["dimension"] == "helpful"
    assert up["target_id"] == "agent:kp_agent:msg-42"
    assert up["score"] == 5

    # 同一玩家同一条消息切换为踩：更新同一行，不新增。
    down = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="kp_agent",
        message_id="msg-42",
        rating="down",
    )
    assert down["id"] == up["id"]
    assert down["score"] == 1

    # AI 玩家 Agent 独立归因，不覆盖 KP Agent 的反馈。
    player = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="ai_player_agent",
        message_id="msg-99",
        rating="up",
    )
    assert player["target_id"] == "agent:ai_player_agent:msg-99"
    assert player["id"] != up["id"]

    with db_session() as session:
        rows = list(
            session.scalars(
                select(Feedback)
                .where(Feedback.room_id == room_id)
                .order_by(Feedback.id)
            ).all()
        )
    assert len(rows) == 2
    by_target = {row.target_id: row for row in rows}
    assert by_target["agent:kp_agent:msg-42"].score == 1
    assert by_target["agent:ai_player_agent:msg-99"].score == 5
    summary = service.analytics_summary(room_id, profile["id"])
    assert summary["feedback"]["dimensions"]["helpful"]["count"] == 2


def test_agent_message_feedback_without_room_and_validation() -> None:
    profile = _profile()
    service = GameService()
    row = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=None,
        agent_type="character_agent",
        message_id="char-1",
        rating="up",
    )
    assert row["room_id"] == 0
    assert row["target_id"] == "agent:character_agent:char-1"

    with pytest.raises(GameError) as exc:
        service.submit_agent_message_feedback(
            profile_id=profile["id"],
            room_id=None,
            agent_type="unknown_agent",
            message_id="x",
            rating="up",
        )
    assert exc.value.code == "FEEDBACK_AGENT_INVALID"

    with pytest.raises(GameError) as exc:
        service.submit_agent_message_feedback(
            profile_id=profile["id"],
            room_id=None,
            agent_type="kp_agent",
            message_id="x",
            rating="meh",
        )
    assert exc.value.code == "FEEDBACK_RATING_INVALID"

    with pytest.raises(GameError) as exc:
        service.submit_agent_message_feedback(
            profile_id=profile["id"],
            room_id=None,
            agent_type="kp_agent",
            message_id="",
            rating="up",
        )
    assert exc.value.code == "FEEDBACK_MESSAGE_REQUIRED"


def test_frontend_has_agent_feedback_controls_and_endpoint() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    style = Path("app/static/style.css").read_text(encoding="utf-8")
    html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert "/api/v1/feedback/agent-message" in script
    assert "appendAgentFeedbackControl" in script
    assert 'agentType: "kp_agent"' in script
    assert 'agentType: "ai_player_agent"' not in script  # 由消息角色动态判定
    assert 'agentType: "character_agent"' in script
    assert "agent-feedback" in style
    assert "style.css?v=20261216-09" in html
