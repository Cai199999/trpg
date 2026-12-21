"""故事 Agent 拆分：故事生成 Agent 与对局主持 Agent 的职责/飞轮边界。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.application.agent_registry import get_agent
from app.application.flywheel_service import aggregate, summarize_room
from app.domain.story_flywheel import (
    AGENT_FLYWHEEL_SCOPES,
    agent_hard_passed,
    agent_promotion_decision,
    compare_agent_to_baseline,
    compare_host_agent_to_baseline,
    compare_story_agent_to_baseline,
    host_interaction_flywheel,
    split_flywheel_metrics,
    story_generation_flywheel,
)
from app.application.story_generator_service import StoryGeneratorService


def _run_sheet() -> dict[str, Any]:
    sheet = StoryGeneratorService().generate(
        ruleset_id="custom_d100",
        ruleset_version="2.0",
        character_schema_version="2.0",
        tags=["ocean", "investigation", "dark"],
        difficulty="standard",
        duration_min=30,
        character={"name": "记者", "important_person": "失踪者", "meaningful_place": "旧灯塔"},
        seed=3,
    )
    sheet["story_review"] = {
        "ok": True,
        "error_count": 0,
        "warning_count": 1,
        "revision_count": 0,
        "llm_review_used": False,
    }
    return sheet


def _room_metrics() -> dict[str, Any]:
    sheet = _run_sheet()
    return summarize_room(
        {
            "room_id": 1,
            "completed": True,
            "turns": 3,
            "errors": 0,
            "llm_errors": 0,
            "fallbacks": 0,
            "secret_leaks": [],
            "secret_line_leaks": [],
            "node_leaks": [],
            "ending_leaks": [],
            "dm_leaks": [],
        },
        snapshots=[
            {
                "required_fact_recall": 1.0,
                "clue_source_visibility": {"source_visible_rate": 1.0},
                "narration_validation": {
                    "issues": [],
                    "semantic": {"issues": []},
                },
            }
        ],
        events=[],
        state={"ending_id": "ending_escape"},
        run_sheet=sheet,
        duration_min=30,
    )


def test_story_and_host_agents_are_distinct_in_registry() -> None:
    story = get_agent("story.generator")
    host = get_agent("gm.coc")
    assist = get_agent("gm.assist")
    assert story is not None and story.flywheel_scope == "story_agent"
    assert host is not None and host.flywheel_scope == "host_agent"
    assert assist is not None and assist.flywheel_scope == "kp_agent"
    assert assist.kind == "llm"
    assert get_agent("story.prep").flywheel_scope == "story_agent"
    assert "故事生成 Agent" in story.name
    assert "对局主持 Agent" in host.name
    assert set(AGENT_FLYWHEEL_SCOPES) == {"story_agent", "host_agent"}


def test_room_summary_splits_generation_and_interaction_flywheels() -> None:
    room = _room_metrics()
    split = room["flywheel_split"]
    story = split["story_agent"]
    host = split["host_agent"]
    assert story["agent_type"] == "story_agent"
    assert story["scope"] == "story_generation"
    assert "story_review_error_count" in story["metrics"]
    assert "story_review_warning_count" in story["metrics"]
    assert "completion_rate" not in story["metrics"]
    assert "required_fact_recall_avg" not in story["metrics"]
    assert host["agent_type"] == "host_agent"
    assert host["scope"] == "host_interaction"
    assert "completion_rate" in host["metrics"]
    assert "required_fact_recall_avg" in host["metrics"]
    assert "story_review_error_count" not in host["metrics"]
    assert story["score"] is not None
    assert host["score"] is not None
    assert room["agent_flywheels"]["story_agent"]["score"] == story["score"]
    assert room["agent_flywheels"]["host_agent"]["score"] == host["score"]

    other = dict(room, room_id=2)
    summary = aggregate([room, other])
    assert summary["flywheel_split"]["story_agent"]["score"] is not None
    assert summary["flywheel_split"]["host_agent"]["score"] is not None
    assert "story_agent" in summary["agent_flywheels"]
    assert "host_agent" in summary["agent_flywheels"]


def test_generation_degradation_only_fails_story_agent() -> None:
    base = {
        "story_depth_profile_complete_rate": 1.0,
        "story_event_graph_orphans": 0,
        "story_planning_consistency_ok": True,
        "story_review_ok": True,
        "story_review_error_count": 0,
        "story_review_warning_count": 0,
        "foreshadowing_total": 5,
        "foreshadowing_paid": 5,
        "foreshadowing_overdue": 0,
    }
    degraded = dict(base, story_review_error_count=1)
    assert story_generation_flywheel(base)["hard_pass"]["passed"] is True
    assert story_generation_flywheel(degraded)["hard_pass"]["passed"] is False
    assert host_interaction_flywheel(degraded)["hard_pass"]["passed"] is True
    assert compare_story_agent_to_baseline(degraded, base)["regression"] is True
    assert compare_host_agent_to_baseline(degraded, base)["regression"] is False
    assert agent_hard_passed(degraded, "story_agent")[0] is False
    assert agent_hard_passed(degraded, "host_agent")[0] is True
    decision = agent_promotion_decision(degraded, base, "story_agent")
    assert decision["decision"] == "reject"


def test_interaction_degradation_only_fails_host_agent() -> None:
    base = {
        "completion_rate": 1.0,
        "ending_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "clue_source_visibility_avg": 1.0,
        "core_clue_acquisition_rate": 0.7,
        "contradictions": 0,
        "tool_failures": 0,
        "guide_stuck_turns": 0,
        "replan_turns": 0,
        "secret_leaks": 0,
        "secret_line_leaks": 0,
        "node_leaks": 0,
        "ending_leaks": 0,
        "dm_leaks": 0,
        "errors": 0,
        "checks_missing_state": 0,
        "unlinked_effects": 0,
    }
    degraded = dict(base, completion_rate=0.5, secret_leaks=1)
    assert host_interaction_flywheel(base)["hard_pass"]["passed"] is True
    assert host_interaction_flywheel(degraded)["hard_pass"]["passed"] is False
    assert story_generation_flywheel(degraded)["hard_pass"]["passed"] is True
    assert compare_host_agent_to_baseline(degraded, base)["regression"] is True
    assert compare_story_agent_to_baseline(degraded, base)["regression"] is False
    assert agent_hard_passed(degraded, "host_agent")[0] is False
    assert agent_promotion_decision(degraded, base, "host_agent")["decision"] == "reject"
    assert agent_promotion_decision(base, base, "host_agent")["decision"] == "promote"


def test_split_baselines_are_first_version_and_ci_ready() -> None:
    for name, agent_type, scope in (
        ("agent_story.json", "story_agent", "story_generation"),
        ("agent_host.json", "host_agent", "host_interaction"),
    ):
        path = Path("data/golden/flywheel") / name
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["agent_type"] == agent_type
        assert data["scope"] == scope
        assert data["mock"] is False
        assert data["hard_pass"]["passed"] is True
        assert data["promotion"]["decision"] == "promote"
        assert data["summary"]["samples"] == 8
        assert data["experiment"]["model"] == "deepseek-flash"
        assert data["summary"]["score"] is not None
    script = Path("scripts/flywheel_ci.py").read_text(encoding="utf-8")
    assert "agent_story.json" in script
    assert "agent_host.json" in script


def test_report_markdown_shows_split_flywheels_by_default() -> None:
    from app.application.flywheel_service import report_markdown

    report = {
        "scenarios": ["custom"],
        "provider": "deepseek",
        "model": "deepseek-flash",
        "leaks": 0,
        "summary": {
            "rooms": 1,
            "replay_samples": 1,
            "completion_rate": 1.0,
            "ending_rate": 1.0,
            "anchor_hit_rate": 1.0,
            "required_fact_recall_avg": 1.0,
            "contradictions": 0,
            "validation_blocked": 0,
            "guide_stuck_turns": 0,
            "replan_turns": 0,
            "tool_failures": 0,
            "unlinked_effects": 0,
            "replay_consistent": True,
            "story_depth_profile_complete_rate": 1.0,
            "story_event_graph_orphans": 0,
            "story_planning_consistency_ok": True,
            "story_review_ok": True,
            "story_review_error_count": 0,
            "story_review_warning_count": 0,
            "foreshadowing_total": 1,
            "foreshadowing_paid": 1,
            "foreshadowing_overdue": 0,
            "collaboration": {
                "agent_feedback": {
                    "by_agent": {
                        "host_agent": {"total": 1, "helpful_rate": 1.0},
                        "story_agent": {"total": 1, "helpful_rate": 0.5},
                    }
                }
            },
        },
    }
    markdown = report_markdown(report)
    assert "## 拆分飞轮（默认展示：故事生成 Agent / 对局主持 Agent）" in markdown
    assert "故事生成 Agent" in markdown
    assert "对局主持 Agent" in markdown
    assert "旧 kp_agent 别名" in markdown


def test_flywheel_ci_outputs_split_flywheel_decisions() -> None:
    import contextlib
    import io

    from scripts.flywheel_ci import main

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main(
            [
                "--baseline",
                "data/golden/flywheel/agent_story.json",
                "--baseline",
                "data/golden/flywheel/agent_host.json",
            ]
        )
    assert code == 0
    report = json.loads(buffer.getvalue())
    assert set(report["split_flywheels"]) == {"story_agent", "host_agent"}
    for agent_type in ("story_agent", "host_agent"):
        entry = report["split_flywheels"][agent_type]
        assert entry["decision"] == "promote"
        assert entry["recommendation"] == "promote"
        assert entry["rollback_recommended"] is False


def test_split_baseline_derivation_records_generation_and_host_versions() -> None:
    from scripts.story_agent_split_baseline import DEFAULT_INPUTS, build_baselines

    story, host = build_baselines(DEFAULT_INPUTS)
    for payload in (story, host):
        exp = payload["experiment"]
        assert exp["story_generation_model"]
        assert exp["story_generation_prompt_version"]
        assert exp["host_agent_model"]
        assert exp["host_agent_prompt_version"]
        assert exp["sources"]
