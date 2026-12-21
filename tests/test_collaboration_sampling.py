"""P1-2 协同事件采样：纯函数聚合、Agent 奖惩规则与报告展示。"""

from __future__ import annotations

from app.domain.agent_feedback import encode_agent_feedback_comment
from app.domain.story_flywheel import (
    failure_attribution,
    summarize_agent_flywheels,
    summarize_collaboration,
)


def _event(event_type: str, payload: dict | None = None) -> dict:
    return {"type": event_type, "payload": payload or {}}


def _events() -> list[dict]:
    return [
        _event("narrative.completed", {"progress": {"node_advanced": True}}),
        _event(
            "room.chat",
            {
                "ai": True,
                "proposal_id": "p1",
                "proposal_status": "proposed",
                "proposal_member_id": 9,
                "narrative_seq": 1,
            },
        ),
        _event(
            "room.chat",
            {
                "ai": True,
                "proposal_id": "p2",
                "proposal_status": "proposed",
                "proposal_member_id": 9,
                "narrative_seq": 1,
            },
        ),
        _event(
            "action.declared",
            {"member_id": 1, "ai": False, "edit_count": 2, "input_type": "free_text"},
        ),
        # 玩家行动已提交、GM 未输出时 AI 又提议：抢话违规。
        _event(
            "room.chat",
            {
                "ai": True,
                "proposal_id": "p4",
                "proposal_status": "proposed",
                "proposal_member_id": 6,
                "narrative_seq": 1,
            },
        ),
        _event(
            "room.chat",
            {
                "ai": False,
                "system": True,
                "proposal_id": "p1",
                "proposal_status": "accepted",
                "proposal_member_id": 9,
            },
        ),
        _event("action.declared", {"member_id": 10, "ai": True}),
        _event("action.declared", {"member_id": 9, "ai": True}),
        _event("node.resolved", {"node_id": "n1", "turn_id": "t1"}),
        _event("narrative.completed", {"progress": {"node_advanced": True}}),
        _event(
            "room.chat",
            {
                "ai": False,
                "system": True,
                "proposal_id": "p3",
                "proposal_status": "rejected",
                "proposal_member_id": 8,
            },
        ),
        _event("action.declared", {"member_id": 2, "ai": False, "edit_count": 0}),
        _event("narrative.completed", {"progress": {}}),
        _event("turn.violation", {"kind": "out_of_turn", "member_id": 2}),
        _event("narration.swiped", {"turn_id": "t1"}),
        _event("gm.approval.rejected", {"turn_id": "t1"}),
        _event("player.refused", {"turn_id": "t1"}),
        _event("turn.invalid", {"phase": "narrate", "error_kind": "timeout"}),
        _event("llm.fallback", {"phase": "narrate", "invalid_turn": True}),
        _event("recovery.node.created", {"node_id": "recovery_1"}),
        _event("narrative.completed", {"progress": {}}),
        _event("question.asked", {"question_id": "q1", "member_id": 1}),
        _event(
            "question.answered",
            {"question_id": "q1", "member_id": 1, "edit_count": 1},
        ),
        _event(
            "node.choice_required",
            {
                "ending_choices": [{"choice": "escape", "available": True}],
                "terminal_wait": {"new_info": ["潮水退去"], "consequence": {}},
            },
        ),
        _event(
            "action.declared",
            {"member_id": 2, "ai": False, "edit_count": 0},
        ),
        _event(
            "node.choice_required",
            {"ending_choices": [], "terminal_wait": {"new_info": []}},
        ),
        _event("story.prep.updated", {"message_count": 1}),
        _event("story.blueprint.stage_updated", {"stage": "outline"}),
        _event("room.published", {"story_brief_edited": True}),
        _event(
            "story.blueprint.stage_approved",
            {"stage": "outline", "materialized": True},
        ),
        _event("story.blueprint.stage_rejected", {"stage": "outline"}),
        _event(
            "story.finalized",
            {"story_brief_applied": True, "story_brief_edited": True},
        ),
    ]


def test_summarize_collaboration_samples_p1_events() -> None:
    state = {
        "turn_order": [1, 2],
        "turn_member_id": 1,
        "ai_proposals": {
            "p1": {"status": "accepted", "member_id": 9},
            "p2": {"status": "pending", "member_id": 9},
            "p3": {"status": "rejected", "member_id": 8},
        },
    }
    summary = summarize_collaboration(_events(), state, [])

    story = summary["story_collaboration"]
    assert story["brief_edits"] == 3  # prep.updated + stage_updated + published edited
    assert story["draft_approvals"] == 1
    assert story["draft_rejections"] == 1
    assert story["draft_materialized"] == 1
    assert story["brief_applied"] == 1
    assert story["draft_adoption_rate"] == 1.0
    assert story["brief_adoption_rate"] == 0.333

    followups = summary["ai_proposal_followups"]
    assert followups["accepted"] == {
        "resolved": 1,
        "next_turn_completed": 1,
        "next_turn_productive": 1,
    }
    assert followups["rejected"] == {
        "resolved": 1,
        "next_turn_completed": 1,
        "next_turn_productive": 0,
    }
    assert followups["accepted_next_turn_completion_rate"] == 1.0
    assert followups["accepted_next_turn_productive_rate"] == 1.0
    assert followups["rejected_next_turn_productive_rate"] == 0.0

    player = summary["player_collaboration"]
    assert player["edit_total"] == 3
    assert player["edit_turns"] == 2
    assert player["narration_swipes"] == 1
    assert player["gm_approval_rejected"] == 1
    assert player["player_refusals"] == 1
    assert player["corrections"] == 2
    assert player["failed_turns"] == 1
    assert player["fallback_turns"] == 1
    assert player["recovery_turns"] == 1
    assert player["recovery_next_turn_completed"] == 1
    assert player["recovery_completion_rate"] == 1.0

    assert summary["ask_player"] == {
        "asked": 1,
        "answered": 1,
        "unanswered": 0,
        "answer_rate": 1.0,
    }
    wait = summary["terminal_wait"]
    assert wait["events"] == 2
    assert wait["with_info_or_cost"] == 1
    assert wait["info_or_cost_rate"] == 0.5
    assert wait["responded"] == 1
    assert wait["response_rate"] == 0.5

    turn = summary["turn_taking"]
    assert turn["human_action_turns"] == 3
    assert turn["rotations"] == 1
    assert turn["out_of_turn_violations"] == 1
    assert turn["ai_direct_actions"] == 2
    assert turn["ai_authorized_actions"] == 1
    assert turn["ai_proxy_action_violations"] == 1
    assert turn["ai_duplicate_proposal_violations"] == 1
    assert turn["ai_unsolicited_proposal_violations"] == 1
    assert turn["ai_violations_total"] == 4

    # 旧数据没有 proposal_status 元数据时，不把 AI 行动误判为代答违规。
    legacy = summarize_collaboration(
        [
            _event("narrative.completed"),
            _event("action.declared", {"member_id": 9, "ai": True}),
            _event("narrative.completed"),
        ],
        {},
        [],
    )
    assert legacy["turn_taking"]["ai_proxy_action_violations"] == 0
    assert legacy["turn_taking"]["ai_direct_actions"] == 1


def test_agent_scorecards_add_independent_rewards_and_penalties() -> None:
    state = {
        "ai_proposals": {
            "p1": {"status": "accepted", "member_id": 9},
            "p3": {"status": "rejected", "member_id": 8},
        }
    }
    feedback = [
        {
            "target_type": "message",
            "dimension": "helpful",
            "target_id": "agent:kp_agent:1",
            "score": 1,
            "comment": encode_agent_feedback_comment(["factual_error"], "时间线错误"),
        },
        {
            "target_type": "message",
            "dimension": "helpful",
            "target_id": "agent:ai_player_agent:2",
            "score": 5,
            "comment": encode_agent_feedback_comment(["helpful"], ""),
        },
    ]
    collab = summarize_collaboration(_events(), state, feedback)
    scorecards = summarize_agent_flywheels(
        collab,
        {
            "required_fact_recall_avg": 1.0,
            "clue_source_visibility_avg": 1.0,
            "story_review_ok": True,
        },
    )
    kp = scorecards["kp_agent"]
    assert "kp.turn_invalid" in kp["penalties"]
    assert "kp.terminal_wait_without_info_or_cost" in kp["penalties"]
    assert "kp.story_draft_rejected" in kp["penalties"]
    assert "kp.story_brief_adopted" in kp["rewards"]
    assert "kp.ask_player_responsive" in kp["rewards"]
    assert kp["penalty_count"] == len(kp["penalties"])
    assert kp["reward_count"] == len(kp["rewards"])
    assert kp["feedback"]["down"] == 1

    ai_player = scorecards["ai_player_agent"]
    assert "ai.duplicate_proposals" in ai_player["penalties"]
    assert "ai.unsolicited_proposals" in ai_player["penalties"]
    assert "ai.proxy_action" in ai_player["penalties"]
    assert "ai.rejected_proposals" in ai_player["penalties"]
    assert "ai.proposals_accepted" in ai_player["rewards"]
    assert "ai.accepted_followup_completed" in ai_player["rewards"]
    assert "ai.helpful_feedback" in ai_player["rewards"]

    attribution = failure_attribution(
        {
            "collaboration": collab,
            "helpful_rate": 0.5,
        }
    )
    codes = {row["code"] for row in attribution}
    assert "kp.turn_invalid" in codes
    assert "kp.terminal_wait_without_info_or_cost" in codes
    assert "kp.ask_player_unanswered" not in codes
    assert "turn.out_of_turn_violation" in codes
    assert "ai.turn_taking_violation" in codes


def test_collaboration_summary_feeds_report_markdown() -> None:
    from app.application.flywheel_service import report_markdown

    collab = {
        "collaboration_score_avg": 0.8,
        "story_collaboration": {
            "brief_edits": 2,
            "draft_approvals": 1,
            "draft_rejections": 0,
            "draft_materialized": 1,
            "brief_applied": 1,
        },
        "ai_proposal_followups": {
            "accepted": {"resolved": 2, "next_turn_completed": 2},
            "rejected": {"resolved": 1, "next_turn_completed": 1},
            "accepted_next_turn_completion_rate": 1.0,
            "accepted_next_turn_productive_rate": 0.5,
            "rejected_next_turn_completion_rate": 1.0,
            "rejected_next_turn_productive_rate": 0.0,
        },
        "player_collaboration": {
            "edit_total": 3,
            "corrections": 1,
            "failed_turns": 0,
            "recovery_turns": 1,
            "recovery_completion_rate": 1.0,
        },
        "terminal_wait": {"info_or_cost_rate": 1.0, "response_rate": 1.0},
        "turn_taking": {"human_action_turns": 4, "rotations": 2, "ai_violations_total": 0},
        "agent_feedback": {"by_reason": {"factual_error": 1}},
    }
    summary = {
        "rooms": 1,
        "replay_samples": 1,
        "completion_rate": 1.0,
        "ending_rate": 1.0,
        "anchor_hit_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "core_clue_acquisition_rate": 1.0,
        "conclusion_formation_rate": 1.0,
        "evidence_independence_rate": 1.0,
        "reasoning_hit_rate": 1.0,
        "ending_distribution": {"ending_escape": 1},
        "deadlock_rate": 0.0,
        "contradictions": 0,
        "validation_blocked": 0,
        "guide_stuck_turns": 0,
        "replan_turns": 0,
        "tool_failures": 0,
        "plan_retries": 0,
        "intent_pre_used": 0,
        "intent_pre_turns": 0,
        "intent_pre_used_rate": 0.0,
        "intent_pre_latency_ms_avg": 0,
        "intent_pre_tokens": 0,
        "intent_cache_used": 0,
        "intent_cache_turns": 0,
        "intent_cache_used_rate": 0.0,
        "extra_turns": 0,
        "unlinked_effects": 0,
        "replay_consistent": True,
        "llm_calls": 0,
        "total_tokens": 0,
        "llm_latency_ms_total": 0,
        "llm_latency_ms_avg": 0,
        "avg_action_latency_ms": 0,
        "rag_hits": 0,
        "rag_injected": 0,
        "rag_used": 0,
        "rag_used_rate": 0.0,
        "rag_sources": {},
        "required_fact_sources": {},
        "story_tier": "story_30",
        "story_depth_profile_complete_rate": 1.0,
        "story_event_graph_orphans": 0,
        "story_planning_consistency_ok": True,
        "story_review_error_count": 0,
        "story_review_warning_count": 0,
        "clue_source_visibility_avg": 1.0,
        "foreshadowing_paid": 0,
        "foreshadowing_overdue": 0,
        "foreshadowing_unresolved_rate": 0.0,
        "collaboration": collab,
        "helpful_rate": 1.0,
    }
    report = {
        "scenarios": ["custom"],
        "provider": "deepseek",
        "model": "deepseek-flash",
        "leaks": 0,
        "summary": summary,
    }
    markdown = report_markdown(report)
    assert "协同·GM 故事改稿/草稿" in markdown
    assert "协同·AI 提议下一回合" in markdown
    assert "协同·轮转与 AI 违规" in markdown
    assert "factual_error" in markdown


def test_story_prep_and_publish_emit_sampling_events() -> None:
    from sqlalchemy import select

    from app.application.game_service import GameService
    from app.application.profile_service import ProfileService
    from app.application.room_service import RoomCreateSpec, RoomService
    from app.infrastructure.db.models import Event
    from app.infrastructure.db.session import db_session

    gm = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "custom"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=gm["id"],
            ruleset_id="custom_d100",
            content_pack_id="custom_lighthouse",
            story_source="generated",
            tags=["ocean", "investigation", "dark"],
            difficulty="standard",
            time_target_min=30,
            adventure="潮水涨满前的旧码头连续有人失踪，调查者必须查清真相",
            dm_mode=True,
            visibility="public",
        )
    )
    service = GameService()
    chat = service.story_chat(room_id, gm["id"], [])
    follow_up = service.story_chat(
        room_id,
        gm["id"],
        [{"role": "user", "content": "增加一个海蚀洞场景"}],
    )
    assert follow_up["brief"]["notes"] == ["增加一个海蚀洞场景"]
    modified = dict(chat["brief"])
    modified["synopsis"] = "修改后的梗概：潮水退去后，灯塔下露出旧船骸。"
    modified["notes"] = ["增加海蚀洞", "加强退潮时间锚"]
    service.publish_gm_room(room_id, gm["id"], modified)

    with db_session() as session:
        rows = list(
            session.scalars(
                select(Event).where(Event.room_id == room_id).order_by(Event.seq)
            ).all()
        )
        events = [
            {"type": row.type, "payload": dict(row.payload_json or {})}
            for row in rows
        ]
    prep_events = [item for item in events if item["type"] == "story.prep.updated"]
    assert len(prep_events) == 1
    assert prep_events[0]["payload"]["message_count"] == 1
    published = [item for item in events if item["type"] == "room.published"][0]
    assert published["payload"]["story_brief_edited"] is True
    assert published["payload"]["story_brief_note_count"] == 2

    summary = summarize_collaboration(events, {}, [])
    story = summary["story_collaboration"]
    assert story["brief_edits"] == 2
    assert story["brief_applied"] == 0
