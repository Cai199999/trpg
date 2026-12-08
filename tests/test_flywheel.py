from app.application.flywheel_service import (
    aggregate,
    compare_to_baseline,
    replay_signature,
    summarize_room,
)


def _snapshot(
    *,
    recall: float = 1.0,
    missing: int = 0,
    issues: int = 0,
    blocked: bool = False,
    guide: int = 0,
    tool_failed: bool = False,
) -> dict:
    return {
        "required_fact_recall": recall,
        "missing_required_facts": ["f"] * missing,
        "narration_validation": {
            "issues": [{"code": "state.number_mismatch"}] * issues,
            "semantic": {"issues": []},
            "blocked": blocked,
        },
        "extra": {
            "guard_issues": ["state.number_mismatch"] if blocked else [],
            "guide": {"attempt_count": guide, "exhausted": guide >= 3},
        },
        "guide_attempt_count": guide,
        "replan_triggered": guide >= 3,
        "routing_decision": {"source": "llm"},
        "intent_label": "investigate",
        "tool_calls": [{"tool": "use_item", "ok": False}] if tool_failed else [],
    }


def _events(*, linked: bool) -> list[dict]:
    applied = {
        "type": "effect.applied",
        "payload": {
            "field": "san",
            "before": 50,
            "after": 45,
        },
    }
    if linked:
        return [
            applied,
            {
                "type": "state.changed",
                "payload": {"field": "san", "before": 50, "after": 45},
            },
        ]
    return [applied]


def test_summarize_room_collects_flywheel_metrics() -> None:
    room = summarize_room(
        {
            "room_id": 1,
            "completed": True,
            "turns": 3,
            "llm_errors": 0,
            "fallbacks": 0,
            "secret_leaks": ["secret"],
            "secret_line_leaks": [],
            "node_leaks": [],
            "ending_leaks": [],
            "dm_leaks": [],
        },
        snapshots=[
            _snapshot(recall=1.0, guide=0),
            _snapshot(
                recall=0.5,
                missing=1,
                issues=2,
                blocked=True,
                guide=3,
                tool_failed=True,
            ),
        ],
        events=_events(linked=False),
        state={"current_node_id": "kn_02", "resolved_nodes": ["kn_01"], "clues": []},
        run_sheet={
            "key_nodes": [
                {"id": "kn_01", "links": [{"to": "kn_02"}]},
                {"id": "kn_02", "links": []},
            ]
        },
    )
    assert room["required_fact_recall_avg"] == 0.75
    assert room["missing_required_facts"] == 1
    assert room["contradictions"] == 2
    assert room["validation_blocked"] == 1
    assert room["flagged_turns"] == 1
    assert room["guide_stuck_turns"] == 1
    assert room["tool_failures"] == 1
    assert room["unlinked_effects"] == 1
    assert room["anchor_hit_rate"] == 0.5
    assert room["secret_leaks"] == 1


def test_aggregate_detects_replay_mismatch() -> None:
    base = {
        "room_id": 1,
        "completed": True,
        "ending_reached": True,
        "turns": 1,
        "errors": 0,
        "llm_errors": 0,
        "llm_fallbacks": 0,
        "required_fact_recall_avg": 1.0,
        "required_fact_samples": 1,
        "missing_required_facts": 0,
        "contradictions": 0,
        "validation_blocked": 0,
        "flagged_turns": 0,
        "guide_attempts": {"0": 1},
        "guide_stuck_turns": 0,
        "replan_turns": 0,
        "routing_sources": {"llm": 1},
        "intents": {"investigate": 1},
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
        "signature": replay_signature(
            {"current_node_id": "kn_01"}, [{"type": "node.resolved"}]
        ),
    }
    same = aggregate([dict(base), dict(base, room_id=2)])
    assert same["replay_consistent"] is True
    changed = dict(base, room_id=2)
    changed["signature"] = replay_signature(
        {"current_node_id": "kn_02"}, [{"type": "node.resolved"}]
    )
    assert aggregate([dict(base), changed])["replay_consistent"] is False


def test_compare_to_baseline_flags_regressions() -> None:
    baseline = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "anchor_hit_rate": 1.0,
        "contradictions": 0,
        "tool_failures": 0,
    }
    current = {
        "completion_rate": 0.5,
        "required_fact_recall_avg": 0.8,
        "anchor_hit_rate": 0.8,
        "contradictions": 3,
        "tool_failures": 2,
        "secret_leaks": 1,
        "errors": 1,
        "checks_missing_state": 1,
        "unlinked_effects": 1,
        "replay_consistent": False,
    }
    result = compare_to_baseline(current, baseline)
    assert result["regression"] is True
    assert len(result["reasons"]) >= 6


def test_summarize_room_collects_rag_contribution() -> None:
    room = summarize_room(
        {"room_id": 1, "completed": True, "turns": 1},
        snapshots=[
            {
                "rag_hit_count": 3,
                "rag_injected_count": 2,
                "rag_deduped_count": 1,
                "rag_used_count": 2,
                "rag_sources": {"bm25": 2, "recent": 1},
                "rag_used_sources": {"bm25": 1, "recent": 1},
                "required_fact_sources": {"messages": 2, "retrieval": 1},
            }
        ],
        events=[],
        state={},
        run_sheet={},
    )

    assert room["rag_hits"] == 3
    assert room["rag_injected"] == 2
    assert room["rag_deduped"] == 1
    assert room["rag_used"] == 2
    assert room["rag_used_rate"] == 0.667
    assert room["rag_sources"] == {"bm25": 2, "recent": 1}
    assert room["rag_used_sources"] == {"bm25": 1, "recent": 1}
    assert room["required_fact_sources"] == {"messages": 2, "retrieval": 1}


def test_compare_to_baseline_can_skip_replay_for_real_models() -> None:
    baseline = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 1.0,
        "anchor_hit_rate": 1.0,
        "contradictions": 0,
        "tool_failures": 0,
    }
    current = {**baseline, "replay_consistent": False}

    strict = compare_to_baseline(current, baseline)
    real = compare_to_baseline(current, baseline, require_replay=False)

    assert any("回放" in reason for reason in strict["reasons"])
    assert not any("回放" in reason for reason in real["reasons"])


def test_compare_to_baseline_passes_clean_report() -> None:
    baseline = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 0.8,
        "anchor_hit_rate": 0.8,
        "contradictions": 1,
        "tool_failures": 0,
    }
    current = {
        "completion_rate": 1.0,
        "required_fact_recall_avg": 0.8,
        "anchor_hit_rate": 0.8,
        "contradictions": 1,
        "tool_failures": 0,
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
    result = compare_to_baseline(current, baseline)
    assert result["regression"] is False
    assert result["reasons"] == []
