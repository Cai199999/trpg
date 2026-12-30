"""四档故事飞轮与 Agent 协同/反馈归因指标。"""

from __future__ import annotations

import json

from app.application.flywheel_service import (
    aggregate,
    compare_to_baseline,
    summarize_room,
)
from app.application.story_generator_service import StoryGeneratorService
from app.domain.story_flywheel import (
    STORY_TIERS,
    get_tier_config,
    summarize_agent_feedback,
    summarize_collaboration,
    tier_for_duration,
)


def _run_sheet() -> dict:
    sheet = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=45,
        character={"name": "记者", "important_person": "失踪者", "meaningful_place": "旧灯塔"},
        seed=3,
    )
    sheet["story_review"] = {
        "ok": True,
        "error_count": 0,
        "warning_count": 1,
        "revision_count": 1,
        "llm_review_used": False,
    }
    return sheet


def test_tier_mapping_and_config() -> None:
    assert set(STORY_TIERS) == {"story_30", "story_45", "story_60", "story_long"}
    assert tier_for_duration(30) == "story_30"
    assert tier_for_duration(45) == "story_45"
    assert tier_for_duration(60) == "story_60"
    assert tier_for_duration(90) == "story_long"
    assert get_tier_config("story_45")["duration_min"] == 45
    assert get_tier_config("story_long")["thresholds"]["max_contradiction_increase"] == 2
    assert get_tier_config("story_30")["thresholds"]["max_contradiction_increase"] == 1


def test_summarize_room_includes_v4_and_collaboration_metrics() -> None:
    sheet = _run_sheet()
    events = [
        {"type": "question.asked", "payload": {"question_id": "q1"}},
        {"type": "question.answered", "payload": {"question_id": "q1"}},
        {
            "type": "room.chat",
            "payload": {"ai": True, "proposal_id": "p1", "text": "提议：调查灯塔"},
        },
        {
            "type": "room.chat",
            "payload": {"ai": True, "proposal_id": "p2", "text": "提议：询问见证人"},
        },
        {"type": "room.chat", "payload": {"ai": True, "text": "AI 玩家发言"}},
        {"type": "gm.assist", "payload": {"reply": "辅助"}},
        {"type": "narrative.completed", "payload": {"text": "GM 旁白", "assist_seq": 5}},
        {"type": "node.choice_required", "payload": {"node_id": "kn_01"}},
        {
            "type": "ending.reached",
            "payload": {"ending_id": "ending_escape", "choice_source": "explicit"},
        },
    ]
    state = {
        "ai_proposals": {
            "p1": {"status": "accepted"},
            "p2": {"status": "rejected"},
        },
        "current_node_id": "kn_01",
        "resolved_nodes": [],
        "clues": [],
        "ending_id": "ending_escape",
    }
    feedback_rows = [
        {"target_type": "message", "dimension": "helpful", "target_id": "agent:kp_agent:m1", "score": 5},
        {"target_type": "message", "dimension": "helpful", "target_id": "agent:kp_agent:m2", "score": 1},
        {"target_type": "message", "dimension": "helpful", "target_id": "agent:ai_player_agent:m3", "score": 5},
        {"target_type": "room", "dimension": "overall", "target_id": "1", "score": 4},
    ]
    snapshots = [
        {
            "required_fact_recall": 1.0,
            "clue_source_visibility": {"source_visible_rate": 1.0},
            "narration_validation": {"issues": [], "semantic": {"issues": []}},
        }
    ]
    room = summarize_room(
        {
            "room_id": 1,
            "completed": True,
            "turns": 4,
            "extra_turns": 0,
            "errors": 0,
            "llm_errors": 0,
            "fallbacks": 0,
            "secret_leaks": [],
            "secret_line_leaks": [],
            "node_leaks": [],
            "ending_leaks": [],
            "dm_leaks": [],
        },
        snapshots=snapshots,
        events=events,
        state=state,
        run_sheet=sheet,
        feedback_rows=feedback_rows,
        duration_min=45,
    )
    assert room["story_tier"] == "story_45"
    assert room["clue_source_visibility_avg"] == 1.0
    assert room["story_depth_profile_complete_rate"] == 1.0
    assert room["story_event_graph_orphans"] == 0
    assert room["story_planning_consistency_ok"] is True
    assert room["story_review_ok"] is True
    assert room["story_review_warning_count"] == 1
    assert room["foreshadowing_total"] >= 1
    assert room["narrative_misleading_clues"] == 1
    collab = room["collaboration"]
    assert collab["questions_asked"] == 1
    assert collab["questions_answered"] == 1
    assert collab["ask_answer_rate"] == 1.0
    assert collab["terminal_wait_turns"] == 1
    assert collab["explicit_ending"] is True
    assert collab["ai_proposals"]["accepted"] == 1
    assert collab["ai_proposals"]["rejected"] == 1
    assert collab["ai_proposals"]["acceptance_rate"] == 0.5
    assert collab["ai_player_messages"] == 3
    assert collab["ai_proposal_messages"] == 2
    assert collab["gm_assist_queries"] == 1
    assert collab["gm_assist_adopted"] == 1
    assert collab["gm_assist_adoption_rate"] == 1.0
    feedback = collab["feedback"]
    assert feedback["total"] == 3
    assert feedback["helpful_rate"] == 0.667
    assert feedback["by_agent"]["kp_agent"]["total"] == 2
    assert feedback["by_agent"]["kp_agent"]["helpful_rate"] == 0.5
    assert feedback["by_agent"]["ai_player_agent"]["helpful_rate"] == 1.0
    assert collab["collaboration_score"] is not None


def test_aggregate_keeps_story_flywheel_and_agent_feedback() -> None:
    base = {
        "room_id": 1,
        "completed": True,
        "ending_reached": True,
        "turns": 2,
        "errors": 0,
        "llm_errors": 0,
        "llm_fallbacks": 0,
        "required_fact_recall_avg": 1.0,
        "required_fact_samples": 1,
        "missing_required_facts": 0,
        "contradictions": 0,
        "validation_blocked": 0,
        "flagged_turns": 0,
        "guide_attempts": {"0": 2},
        "guide_stuck_turns": 0,
        "replan_turns": 0,
        "routing_sources": {"llm": 2},
        "intents": {"investigate": 2},
        "tool_failures": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
        "anchor_hit_rate": 1.0,
        "key_nodes": 1,
        "resolved_nodes": 1,
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "clue_source_visibility_avg": 1.0,
        "story_depth_profile_complete_rate": 1.0,
        "story_event_graph_orphans": 0,
        "story_planning_consistency_ok": True,
        "story_review_ok": True,
        "story_review_warning_count": 0,
        "foreshadowing_overdue": 0,
        "signature": {"state": {}, "events": []},
        "collaboration": {
            "questions_asked": 1,
            "questions_answered": 1,
            "terminal_wait_turns": 0,
            "gm_assist_queries": 1,
            "gm_assist_adopted": 1,
            "collaboration_score": 0.9,
            "ai_proposals": {"accepted": 1, "rejected": 0, "pending": 0},
            "feedback": {
                "total": 1,
                "up": 1,
                "down": 0,
                "helpful_rate": 1.0,
                "by_agent": {
                    "kp_agent": {"total": 1, "up": 1, "down": 0, "helpful_rate": 1.0}
                },
            },
        },
    }
    other = dict(base, room_id=2)
    summary = aggregate([base, other])
    assert summary["story_depth_profile_complete_rate"] == 1.0
    assert summary["clue_source_visibility_avg"] == 1.0
    assert summary["story_planning_consistency_ok"] is True
    assert summary["story_review_ok"] is True
    assert summary["collaboration"]["questions_asked"] == 2
    assert summary["collaboration"]["ai_proposal_accepted"] == 2
    assert summary["collaboration"]["agent_feedback"]["by_agent"]["kp_agent"]["total"] == 2
    assert summary["collaboration"]["collaboration_score_avg"] == 0.9
    assert summary["helpful_rate"] == 1.0


def test_tier_baseline_compare_and_v4_regression_rules() -> None:
    baseline = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "anchor_hit_rate": 1.0,
        "contradictions": 1,
        "tool_failures": 0,
        "clue_source_visibility_avg": 1.0,
        "story_depth_profile_complete_rate": 1.0,
        "foreshadowing_overdue": 0,
        "story_review_warning_count": 0,
        "story_planning_consistency_ok": True,
        "story_event_graph_orphans": 0,
        "story_review_error_count": 0,
        "story_review_ok": True,
    }
    clean = {
        **baseline,
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "errors": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
        "replay_consistent": True,
    }
    assert compare_to_baseline(clean, baseline, tier="story_30")["regression"] is False

    # 同档阈值：长局档允许矛盾 +2，短局档只允许 +1。
    contradictions_plus_2 = dict(clean, contradictions=3)
    assert compare_to_baseline(
        contradictions_plus_2, baseline, tier="story_30"
    )["regression"] is True
    assert compare_to_baseline(
        contradictions_plus_2, baseline, tier="story_long"
    )["regression"] is False

    degraded = dict(
        clean,
        story_planning_consistency_ok=False,
        story_event_graph_orphans=1,
        story_review_error_count=1,
        story_review_ok=False,
        clue_source_visibility_avg=0.8,
        story_depth_profile_complete_rate=0.8,
        foreshadowing_overdue=3,
    )
    result = compare_to_baseline(degraded, baseline, tier="story_30")
    assert result["regression"] is True
    reasons = " ".join(result["reasons"])
    assert "规划一致性" in reasons
    assert "orphan" in reasons
    assert "审查存在 error" in reasons
    assert "线索来源可见性" in reasons
    assert "角色档案深度" in reasons
    assert "伏笔超期" in reasons


def test_agent_feedback_summary_only_counts_helpful_message_rows() -> None:
    summary = summarize_agent_feedback(
        [
            {"target_type": "message", "dimension": "helpful", "target_id": "agent:kp_agent:1", "score": 5},
            {"target_type": "message", "dimension": "helpful", "target_id": "agent:ai_player_agent:2", "score": 1},
            {"target_type": "room", "dimension": "helpful", "target_id": "1", "score": 5},
            {"target_type": "message", "dimension": "overall", "target_id": "agent:kp_agent:3", "score": 5},
        ]
    )
    assert summary["total"] == 2
    assert summary["up"] == 1
    assert summary["down"] == 1
    assert summary["helpful_rate"] == 0.5
    assert summary["by_agent"]["kp_agent"]["total"] == 1
    assert summary["by_agent"]["ai_player_agent"]["total"] == 1


def test_agent_flywheels_and_promotion_decision() -> None:
    from app.domain.story_flywheel import (
        failure_attribution,
        flywheel_quality_score,
        promotion_decision,
        summarize_agent_flywheels,
    )

    collaboration = {
        "gm_assist_queries": 2,
        "gm_assist_adopted": 1,
        "gm_assist_adoption_rate": 0.5,
        "ai_player_messages": 2,
        "ai_proposals": {"total": 2, "accepted": 1, "rejected": 1, "pending": 0, "acceptance_rate": 0.5, "resolution_rate": 1.0},
        "feedback": {
            "total": 3,
            "up": 2,
            "down": 1,
            "helpful_rate": 0.667,
            "by_agent": {
                "kp_agent": {"total": 2, "up": 1, "down": 1, "helpful_rate": 0.5},
                "ai_player_agent": {"total": 1, "up": 1, "down": 0, "helpful_rate": 1.0},
                "character_agent": {"total": 0, "up": 0, "down": 0, "helpful_rate": None},
            },
        },
    }
    metrics = {
        "required_fact_recall_avg": 1.0,
        "clue_source_visibility_avg": 1.0,
        "story_review_ok": True,
        "secret_leaks": [],
        "secret_line_leaks": [],
        "node_leaks": [],
        "ending_leaks": [],
        "dm_leaks": [],
    }
    agents = summarize_agent_flywheels(collaboration, metrics)
    assert agents["kp_agent"]["agent_type"] == "kp_agent"
    assert agents["kp_agent"]["feedback"]["helpful_rate"] == 0.5
    assert agents["kp_agent"]["score"] is not None
    assert agents["ai_player_agent"]["proposals"]["acceptance_rate"] == 0.5
    assert agents["ai_player_agent"]["score"] is not None
    assert agents["character_agent"]["feedback"]["total"] == 0

    good = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "anchor_hit_rate": 1.0,
        "clue_source_visibility_avg": 1.0,
        "story_depth_profile_complete_rate": 1.0,
        "story_review_ok": True,
        "story_review_error_count": 0,
        "story_planning_consistency_ok": True,
        "story_event_graph_orphans": 0,
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "errors": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
        "collaboration": {"collaboration_score_avg": 0.8},
    }
    base = dict(good, collaboration={"collaboration_score_avg": 0.7})
    decision = promotion_decision(good, base, {"regression": False, "reasons": []})
    assert decision["decision"] == "promote"
    assert flywheel_quality_score(good) > flywheel_quality_score(base)

    rejected = promotion_decision(
        {**good, "story_review_error_count": 1},
        base,
        {"regression": False, "reasons": []},
    )
    assert rejected["decision"] == "reject"
    assert rejected["hard_pass"] is False
    assert any("审查" in reason for reason in rejected["reasons"])

    regressed = promotion_decision(
        good,
        base,
        {"regression": True, "reasons": ["工具失败数增加超过阈值"]},
    )
    assert regressed["decision"] == "reject"
    assert regressed["regression"] is True

    attributed = failure_attribution(
        {
            **good,
            "secret_leaks": 1,
            "story_review_warning_count": 2,
            "foreshadowing_overdue": 1,
            "helpful_rate": 0.5,
            "collaboration": {
                "ai_proposals": {"rejected": 1, "pending": 1},
                "gm_assist_queries": 2,
                "gm_assist_adopted": 0,
            },
        },
        base,
    )
    categories = {item["category"] for item in attributed}
    assert {"knowledge", "structure", "foreshadowing", "collaboration"} <= categories
    assert any(item["code"] == "knowledge.leaks" for item in attributed)


def test_story_flywheel_report_includes_agent_flywheels() -> None:
    sheet = _run_sheet()
    room = summarize_room(
        {
            "room_id": 1,
            "completed": True,
            "turns": 1,
            "errors": 0,
            "llm_errors": 0,
            "fallbacks": 0,
            "secret_leaks": [],
            "secret_line_leaks": [],
            "node_leaks": [],
            "ending_leaks": [],
            "dm_leaks": [],
        },
        snapshots=[],
        events=[],
        state={},
        run_sheet=sheet,
        feedback_rows=[
            {"target_type": "message", "dimension": "helpful", "target_id": "agent:kp_agent:m1", "score": 5}
        ],
        duration_min=30,
    )
    assert "agent_flywheels" in room
    assert room["agent_flywheels"]["kp_agent"]["feedback"]["helpful_rate"] == 1.0
    assert room["agent_flywheels"]["ai_player_agent"]["feedback"]["total"] == 0


def test_agent_baseline_compare_and_promotion_are_independent() -> None:
    from app.domain.story_flywheel import (
        agent_promotion_decision,
        compare_agent_to_baseline,
    )

    kp_base = {
        "samples": 3,
        "story_review_ok_rate": 1.0,
        "story_review_error_count": 0,
        "required_fact_recall_avg": 1.0,
        "clue_source_visibility_avg": 1.0,
        "gm_assist_adoption_rate": 0.8,
        "helpful_rate": 0.85,
        "leaks_total": 0,
        "tool_failures": 0,
        "errors": 0,
        "score_avg": 0.95,
    }
    kp_cur = dict(kp_base)
    cmp_kp = compare_agent_to_baseline(kp_cur, kp_base, "kp_agent")
    assert cmp_kp["regression"] is False
    assert cmp_kp["hard_pass"] is True
    promote_kp = agent_promotion_decision(kp_cur, kp_base, "kp_agent", cmp_kp)
    assert promote_kp["decision"] == "promote"

    kp_bad = dict(
        kp_cur,
        required_fact_recall_avg=0.8,
        leaks_total=1,
    )
    reject_kp = agent_promotion_decision(kp_bad, kp_base, "kp_agent")
    assert reject_kp["decision"] == "reject"
    assert reject_kp["hard_pass"] is False
    assert any("leaks_total" in reason for reason in reject_kp["reasons"])

    ai_base = {
        "samples": 2,
        "proposal_total": 4,
        "acceptance_rate": 0.75,
        "resolution_rate": 1.0,
        "ai_player_messages": 6,
        "helpful_rate": 0.8,
        "leaks_total": 0,
        "tool_failures": 0,
        "errors": 0,
        "story_review_error_count": 0,
        "score_avg": 0.9,
    }
    ai_cur = dict(ai_base)
    cmp_ai = compare_agent_to_baseline(ai_cur, ai_base, "ai_player_agent")
    assert cmp_ai["regression"] is False
    assert agent_promotion_decision(ai_cur, ai_base, "ai_player_agent", cmp_ai)[
        "decision"
    ] == "promote"
    ai_bad = dict(ai_cur, acceptance_rate=0.5)
    assert compare_agent_to_baseline(ai_bad, ai_base, "ai_player_agent")[
        "regression"
    ] is True
    assert agent_promotion_decision(ai_bad, ai_base, "ai_player_agent")[
        "decision"
    ] == "reject"
    # KP 与 AI 玩家的判定互不合并：AI 子飞轮回归不影响 KP 子飞轮结果。
    assert agent_promotion_decision(kp_cur, kp_base, "kp_agent", cmp_kp)[
        "decision"
    ] == "promote"


def test_narrative_quality_metrics_reads_platform_evaluations(tmp_path) -> None:
    from app.application.flywheel_service import narrative_quality_metrics

    sample = {
        "evaluation_id": 11,
        "report": {
            "story": {"title": "测试故事"},
            "rubric_version": "narrative_quality.v1",
            "llm": {
                "status": "used",
                "model": "fake-model",
                "dimensions": {
                    "content_fidelity": {"score": 3},
                    "clue_diversity": {"score": 4},
                },
            },
            "findings": [
                {"dimension": "clue_diversity", "severity": "warning"},
                {"dimension": "content_fidelity", "severity": "error"},
            ],
            "deidentified_experiences": [{"pattern": "p"}, {"pattern": "q"}],
            "revision": {"source_evaluation_id": 10},
            "overall": {
                "score": 55,
                "passed": False,
                "hard_gate_failed": ["fidelity.title_truth_missing_anchors"],
            },
        },
    }
    (tmp_path / "narrative_quality_platform_demo.json").write_text(
        json.dumps(sample, ensure_ascii=False), encoding="utf-8"
    )
    metrics = narrative_quality_metrics(tmp_path)
    assert metrics["samples"] == 1
    assert metrics["passed"] == 0
    assert metrics["average_score"] == 55.0
    assert metrics["dimension_average_scores"]["content_fidelity"] == 3.0
    assert metrics["hard_gate_failure_counts"]["fidelity.title_truth_missing_anchors"] == 1
    assert metrics["revision_linked_samples"] == 1
    assert metrics["sources"][0]["experiences"] == 2


def test_compare_to_baseline_normalizes_additive_counts_by_rooms() -> None:
    """不同房间数的基线对比按每房间均值比较，避免样本数放大误判回归。"""
    shared = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "anchor_hit_rate": 1.0,
        "tool_failures": 0,
        "clue_source_visibility_avg": 1.0,
        "story_depth_profile_complete_rate": 1.0,
        "story_planning_consistency_ok": True,
        "story_event_graph_orphans": 0,
        "story_review_error_count": 0,
        "story_review_ok": True,
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "errors": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
        "replay_consistent": True,
    }
    baseline = {
        **shared,
        "rooms": 2,
        "contradictions": 1,
        "foreshadowing_overdue": 2,
        "story_review_warning_count": 0,
    }
    # 当前 4 个房间：矛盾总数 2、超期总数 4，与基线每房间均值相同。
    current = {
        **shared,
        "rooms": 4,
        "contradictions": 2,
        "foreshadowing_overdue": 4,
        "story_review_warning_count": 0,
    }
    result = compare_to_baseline(current, baseline, tier="story_45")
    assert result["regression"] is False
    assert result["deltas"]["foreshadowing_overdue"] == 0.0
    assert result["deltas"]["contradictions"] == 0.0

    # 每房间超期数从 1.0 升到 2.25（+1.25 > 阈值 1）才判定回归。
    degraded = {**current, "foreshadowing_overdue": 9}
    result = compare_to_baseline(degraded, baseline, tier="story_45")
    assert result["regression"] is True
    assert any("伏笔超期" in reason for reason in result["reasons"])


def test_rejudge_report_recomputes_promotion_without_llm(tmp_path) -> None:
    """门禁规则修复后可按最新规则重判已有真实模型报告并晋升基线。"""
    from scripts.story_tier_baseline import rejudge_report

    baseline_summary = {
        "rooms": 2,
        "completion_rate": 1.0,
        "ending_rate": 1.0,
        "validation_blocked": 0,
        "guide_stuck_turns": 0,
        "replan_turns": 0,
        "required_fact_recall_avg": 1.0,
        "anchor_hit_rate": 1.0,
        "contradictions": 1,
        "tool_failures": 0,
        "clue_source_visibility_avg": 1.0,
        "story_depth_profile_complete_rate": 1.0,
        "story_planning_consistency_ok": True,
        "story_event_graph_orphans": 0,
        "story_review_ok": True,
        "story_review_error_count": 0,
        "story_review_warning_count": 0,
        "foreshadowing_overdue": 2,
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "errors": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
    }
    out_path = tmp_path / "v4_story_45.json"
    out_path.write_text(
        json.dumps({"tier": "story_45", "summary": baseline_summary}, ensure_ascii=False),
        encoding="utf-8",
    )
    current_summary = {
        **baseline_summary,
        "rooms": 4,
        "contradictions": 0,
        "foreshadowing_overdue": 4,
        "replay_samples": 4,
        "replay_consistent": False,
    }
    source = tmp_path / "v4_story_45_rejected.json"
    source.write_text(
        json.dumps(
            {
                "tier": "story_45",
                "model": "deepseek-flash",
                "mock": False,
                "rooms_expected": 4,
                "rooms_completed": 4,
                "effort": "",
                "leaks": 0,
                "summary": current_summary,
                "details": [{"ok": True} for _ in range(4)],
                "hard_flywheel": {"passed": True, "reasons": []},
                "promotion": {"decision": "reject", "hard_pass": True},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    assert rejudge_report(source, str(out_path)) == 0
    saved = json.loads(out_path.read_text(encoding="utf-8"))
    assert saved["promotion"]["decision"] == "promote"
    assert saved["comparison"]["regression"] is False
    assert saved["rejudged_at"]
    assert saved["rejudge_source"] == str(source)
    assert out_path.with_suffix(".md").exists()
