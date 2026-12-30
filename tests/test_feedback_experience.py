"""结构化负反馈自动沉淀经验候选卡：维度评分/原因标签、去重、阈值与脱敏。"""

from __future__ import annotations

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.narrative_experience_service import NarrativeExperienceService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.domain.feedback_experience import (
    AGENT_FEEDBACK_REASON_EXPERIENCE_RULES,
    PLAYER_FEEDBACK_EXPERIENCE_RULES,
)
from app.infrastructure.db.models import NarrativeExperience
from app.infrastructure.db.session import db_session


def _profile(slot: str = "custom") -> dict:
    return next(
        item
        for item in ProfileService().ensure_profiles()
        if item["slot"] == slot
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


def _experiences() -> list[NarrativeExperience]:
    with db_session() as session:
        return list(
            session.scalars(
                select(NarrativeExperience).order_by(NarrativeExperience.id)
            ).all()
        )


def test_player_low_score_feedback_creates_desensitized_candidate() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)
    secret_comment = "守塔人名字和秘密暗线都被直接说漏了"
    result = service.submit_feedback(
        room_id,
        profile["id"],
        "room",
        str(room_id),
        "coherence",
        1,
        secret_comment,
    )
    assert result["recorded"] is True
    candidates = result["experience_candidates"]
    assert len(candidates) == 1
    assert candidates[0]["created"] is True
    assert candidates[0]["dimension"] == "content_fidelity"
    assert candidates[0]["pattern_key"] == "feedback.player.coherence_low"
    assert candidates[0]["status"] == "candidate"
    assert candidates[0]["occurrences"] == 1

    rows = _experiences()
    assert len(rows) == 1
    card = rows[0]
    assert card.source == "feedback"
    assert card.status == "candidate"
    # 玩家评论原文绝不能进入跨故事脱敏经验卡。
    assert secret_comment not in card.pattern
    assert secret_comment not in card.principle
    assert secret_comment not in card.constraint_text
    assert secret_comment not in card.check_hint
    # candidate 不进入生成提示词上下文。
    context = NarrativeExperienceService().generation_context()
    assert context["count"] == 0


def test_player_high_score_and_repeat_low_score_threshold() -> None:
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)

    high = service.submit_feedback(
        room_id, profile["id"], "room", str(room_id), "pacing", 5, "节奏很好"
    )
    assert high["experience_candidates"] == []
    assert _experiences() == []

    # 三个不同对象的低分反馈累积到阈值 3：candidate → validated，仍不自动 active。
    target_ids = ["room", "kn_01", "kn_02"]
    outputs = []
    for target_id in target_ids:
        outputs.append(
            service.submit_feedback(
                room_id, profile["id"], "node", target_id, "pacing", 1
            )
        )
    assert outputs[0]["experience_candidates"][0]["occurrences"] == 1
    assert outputs[1]["experience_candidates"][0]["occurrences"] == 2
    assert outputs[2]["experience_candidates"][0]["occurrences"] == 3
    assert outputs[2]["experience_candidates"][0]["status"] == "validated"
    rows = _experiences()
    assert len(rows) == 1
    assert rows[0].status == "validated"
    assert rows[0].occurrences == 3
    assert rows[0].source == "feedback"
    assert rows[0].dimension == "pacing_playtest"
    assert NarrativeExperienceService().generation_context()["count"] == 0


def test_agent_down_feedback_reason_tags_create_candidates() -> None:
    room_id, profile = _room()
    service = GameService()
    up = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="host_agent",
        message_id="m-up",
        rating="up",
    )
    assert up["experience_candidates"] == []
    assert _experiences() == []

    down = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="host_agent",
        message_id="m-down",
        rating="down",
        reason_tags=["over_explaining", "factual_error", "over_explaining"],
        comment="解释太多，时间线撞车",
    )
    candidates = down["experience_candidates"]
    assert len(candidates) == 2
    assert {item["pattern_key"] for item in candidates} == {
        "feedback.agent.over_explaining",
        "feedback.agent.factual_error",
    }
    rows = _experiences()
    assert len(rows) == 2
    assert all(row.source == "agent_feedback" for row in rows)
    assert all(row.status == "candidate" for row in rows)
    for row in rows:
        assert "时间线撞车" not in row.constraint_text
        assert "解释太多" not in row.check_hint

    # 同一条消息从 down 再次提交改备注不应重复累计 occurrence。
    repeat = service.submit_agent_message_feedback(
        profile_id=profile["id"],
        room_id=room_id,
        agent_type="host_agent",
        message_id="m-down",
        rating="down",
        reason_tags=["over_explaining"],
        comment="换一句备注",
    )
    by_key = {item["pattern_key"]: item for item in repeat["experience_candidates"]}
    assert by_key["feedback.agent.over_explaining"]["occurrences"] == 1


def test_feedback_experience_rules_cover_valid_dimensions_and_can_be_disabled(
    monkeypatch,
) -> None:
    valid_dimensions = {
        "content_fidelity",
        "clue_diversity",
        "npc_specificity",
        "san_endings",
        "pacing_playtest",
        "style_originality",
        "narrative_craft",
    }
    for spec in PLAYER_FEEDBACK_EXPERIENCE_RULES.values():
        assert spec["dimension"] in valid_dimensions
        assert spec["pattern_key"].startswith("feedback.player.")
        assert spec["constraint_text"]
    for spec in AGENT_FEEDBACK_REASON_EXPERIENCE_RULES.values():
        assert spec["dimension"] in valid_dimensions
        assert spec["pattern_key"].startswith("feedback.agent.")
        assert spec["constraint_text"]

    monkeypatch.setattr(settings, "feedback_experience_candidate_enabled", False)
    room_id, profile = _room()
    service = GameService()
    service.start(room_id)
    result = service.submit_feedback(
        room_id, profile["id"], "room", str(room_id), "coherence", 1
    )
    assert result["recorded"] is True
    assert result["experience_candidates"] == []
    assert _experiences() == []


def test_historical_feedback_backfill_is_idempotent_and_respects_threshold() -> None:
    from app.application.feedback_experience_service import (
        backfill_existing_feedback,
    )
    from app.domain.agent_feedback import encode_agent_feedback_comment
    from app.infrastructure.db.models import Feedback

    room_id, _profile_row = _room()
    with db_session() as session:
        # 历史遗留反馈直接入表，不经过新反馈自动候选写入路径。
        for idx in range(3):
            session.add(
                Feedback(
                    room_id=room_id,
                    profile_id_hash=f"legacy-{idx}",
                    target_type="node",
                    target_id=f"kn_0{idx + 1}",
                    dimension="coherence",
                    score=1,
                    comment="历史低分反馈",
                )
            )
        for idx in range(2):
            session.add(
                Feedback(
                    room_id=room_id,
                    profile_id_hash=f"legacy-agent-{idx}",
                    target_type="message",
                    target_id=f"agent:host_agent:legacy-{idx}",
                    dimension="helpful",
                    score=1,
                    comment=encode_agent_feedback_comment(
                        ["over_explaining", "factual_error"], "历史差评"
                    ),
                )
            )
    assert _experiences() == []

    preview = backfill_existing_feedback(dry_run=True)
    assert preview["skipped"] is False
    assert preview["dry_run"] is True
    assert preview["scanned_feedback"] == 5
    assert preview["matched_feedback"] == 5
    assert preview["created"] == 3
    assert preview["validated"] == 1
    assert _experiences() == []

    first = backfill_existing_feedback(dry_run=False)
    assert first["created"] == 3
    assert first["updated"] == 0
    assert first["validated"] == 1
    rows = {row.pattern_key: row for row in _experiences()}
    assert set(rows) == {
        "feedback.player.coherence_low",
        "feedback.agent.over_explaining",
        "feedback.agent.factual_error",
    }
    coherence = rows["feedback.player.coherence_low"]
    assert coherence.source == "feedback"
    assert coherence.occurrences == 3
    assert coherence.status == "validated"
    assert "历史低分反馈" not in coherence.constraint_text
    over = rows["feedback.agent.over_explaining"]
    assert over.source == "agent_feedback"
    assert over.occurrences == 2
    assert over.status == "candidate"
    assert "历史差评" not in over.constraint_text

    # 再次运行：occurrences 取 max(已有, 历史计数)，不重复累加。
    second = backfill_existing_feedback(dry_run=False)
    assert second["created"] == 0
    assert second["updated"] == 0
    assert all(
        item["from_occurrences"] == item["to_occurrences"]
        for item in second["cards"]
    )
    again = {row.pattern_key: row for row in _experiences()}
    assert again["feedback.player.coherence_low"].occurrences == 3
    assert again["feedback.agent.over_explaining"].occurrences == 2
