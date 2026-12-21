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
        agent_type="host_agent",
        message_id="msg-42",
        rating="up",
    )
    assert up["recorded"] is True
    assert up["target_type"] == "message"
    assert up["dimension"] == "helpful"
    assert up["agent_type"] == "host_agent"
    assert up["target_id"] == "agent:host_agent:msg-42"
    assert up["score"] == 5

    # 同一玩家同一条消息切换为踩：更新同一行，不新增。
    # 旧客户端仍发送 kp_agent：写入前归一为 host_agent 别名，命中同一行。
    down = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="kp_agent",
        message_id="msg-42",
        rating="down",
        reason_tags=["over_explaining", "factual_error"],
        comment="解释太多且时间线对不上",
    )
    assert down["id"] == up["id"]
    assert down["agent_type"] == "host_agent"
    assert down["target_id"] == "agent:host_agent:msg-42"
    assert down["score"] == 1
    assert down["reason_tags"] == ["over_explaining", "factual_error"]
    assert down["note"] == "解释太多且时间线对不上"
    assert down["comment"].startswith("[agent-feedback:tags=over_explaining,factual_error]\n")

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
    assert by_target["agent:host_agent:msg-42"].score == 1
    assert by_target["agent:ai_player_agent:msg-99"].score == 5
    summary = service.analytics_summary(room_id, profile["id"])
    assert summary["feedback"]["dimensions"]["helpful"]["count"] == 2
    assert summary["feedback"]["reason_tags"] == {
        "over_explaining": 1,
        "factual_error": 1,
    }
    rows_api = service.list_feedback(room_id, profile["id"])
    kp_row = next(row for row in rows_api if row["target_id"] == "agent:host_agent:msg-42")
    assert kp_row["reason_tags"] == ["over_explaining", "factual_error"]
    assert kp_row["note"] == "解释太多且时间线对不上"

    from app.domain.story_flywheel import summarize_agent_feedback

    agent_summary = summarize_agent_feedback(
        [
            {
                "target_type": "message",
                "dimension": "helpful",
                "target_id": "agent:kp_agent:1",
                "score": 1,
                "comment": kp_row["comment"],
            },
            {
                "target_type": "message",
                "dimension": "helpful",
                "target_id": "agent:ai_player_agent:2",
                "score": 1,
                "comment": "[agent-feedback:tags=ai_overreach]",
            },
            {
                "target_type": "message",
                "dimension": "helpful",
                "target_id": "agent:character_agent:3",
                "score": 5,
                "comment": "[agent-feedback:tags=helpful]",
            },
        ]
    )
    # 旧 target_id agent:kp_agent:* 仍兼容读取到 host_agent，并保留 kp_agent 别名视图。
    assert agent_summary["by_agent"]["host_agent"]["total"] == 1
    assert agent_summary["by_agent"]["host_agent"]["by_reason"] == {
        "over_explaining": 1,
        "factual_error": 1,
    }
    assert agent_summary["by_agent"]["kp_agent"]["by_reason"] == {
        "over_explaining": 1,
        "factual_error": 1,
    }
    assert agent_summary["by_agent"]["ai_player_agent"]["by_reason"] == {
        "ai_overreach": 1
    }
    assert agent_summary["by_agent"]["character_agent"]["by_reason"] == {
        "helpful": 1
    }
    assert agent_summary["by_reason"] == {
        "over_explaining": 1,
        "factual_error": 1,
        "ai_overreach": 1,
        "helpful": 1,
    }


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

    with pytest.raises(GameError) as exc:
        service.submit_agent_message_feedback(
            profile_id=profile["id"],
            room_id=None,
            agent_type="kp_agent",
            message_id="reason-1",
            rating="down",
            reason_tags=["not_a_reason"],
        )
    assert exc.value.code == "FEEDBACK_REASON_INVALID"

    with pytest.raises(GameError) as exc:
        service.submit_agent_message_feedback(
            profile_id=profile["id"],
            room_id=None,
            agent_type="kp_agent",
            message_id="reason-2",
            rating="up",
            reason_tags=["over_explaining"],
        )
    assert exc.value.code == "FEEDBACK_REASON_RATING_MISMATCH"


def test_agent_feedback_reason_codec_roundtrip_and_legacy_comment() -> None:
    from app.domain.agent_feedback import (
        decode_agent_feedback_comment,
        encode_agent_feedback_comment,
        list_agent_feedback_reasons,
        normalize_reason_tags,
    )

    encoded = encode_agent_feedback_comment(["repetitive", "pacing_too_slow"], "  第二幕重复  ")
    assert encoded == "[agent-feedback:tags=repetitive,pacing_too_slow]\n第二幕重复"
    decoded = decode_agent_feedback_comment(encoded)
    assert decoded["reason_tags"] == ["repetitive", "pacing_too_slow"]
    assert decoded["note"] == "第二幕重复"

    # 无标签保留旧纯文本格式，旧评论解析为无标签备注。
    assert encode_agent_feedback_comment([], "普通备注") == "普通备注"
    legacy = decode_agent_feedback_comment("旧反馈")
    assert legacy["reason_tags"] == []
    assert legacy["note"] == "旧反馈"

    tags, error = normalize_reason_tags(["repetitive", "repetitive"], "down")
    assert tags == ["repetitive"]
    assert error is None
    assert normalize_reason_tags(["helpful"], "down")[1] == "FEEDBACK_REASON_RATING_MISMATCH"
    assert normalize_reason_tags(["bogus"], "down")[1] == "FEEDBACK_REASON_INVALID"
    down_labels = [item["label"] for item in list_agent_feedback_reasons("down")]
    up_labels = [item["label"] for item in list_agent_feedback_reasons("up")]
    assert "事实错误" in down_labels and "有帮助" not in down_labels
    assert up_labels == ["有帮助"]


def test_frontend_has_agent_feedback_controls_and_endpoint() -> None:
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    style = Path("app/static/style.css").read_text(encoding="utf-8")
    html = Path("app/static/index.html").read_text(encoding="utf-8")
    assert "/api/v1/feedback/agent-message" in script
    assert "/api/v1/feedback/agent-message/reasons" in script
    assert "agent-feedback-panel" in script
    assert "reason_tags" in script
    assert "appendAgentFeedbackControl" in script
    assert 'return "host_agent"' in script
    assert 'agentType: "story_agent"' in script
    assert 'agentType: "kp_agent"' in script  # 人类 KP 辅助面板保留独立 kp_agent
    assert 'agentType: "ai_player_agent"' not in script  # 由消息角色动态判定
    assert 'agentType: "character_agent"' in script
    assert "agent-feedback" in style
    assert "agent-feedback-panel" in style
    assert "style.css?v=20261217-01" in html


def test_agent_message_feedback_defaults_to_host_agent_and_legacy_alias_reads() -> None:
    from app.api.schemas import AgentMessageFeedbackRequest
    from app.domain.story_flywheel import summarize_agent_feedback

    schema = AgentMessageFeedbackRequest(profile_id=1, message_id="default-msg")
    assert schema.agent_type == "host_agent"

    profile = _profile()
    service = GameService()
    row = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=None,
        message_id="default-target",
        rating="up",
    )
    assert row["target_id"] == "agent:host_agent:default-target"
    assert row["agent_type"] == "host_agent"

    # 旧数据 agent:kp_agent:* 兼容读取为 host_agent，同时保留 kp_agent 别名视图。
    legacy = summarize_agent_feedback(
        [
            {
                "target_type": "message",
                "dimension": "helpful",
                "target_id": "agent:kp_agent:legacy-1",
                "score": 1,
                "comment": "[agent-feedback:tags=factual_error]",
            }
        ]
    )
    assert legacy["by_agent"]["host_agent"]["total"] == 1
    assert legacy["by_agent"]["kp_agent"]["total"] == 1
    assert legacy["by_agent"]["kp_agent"]["alias_of"] == "host_agent"
    assert legacy["canonical_by_agent"]["host_agent"]["total"] == 1
    assert "kp_agent" not in legacy["canonical_by_agent"]
