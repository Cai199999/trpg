from app.domain.story_graph import (
    condition_matches,
    record_resolution,
    resolve_outcome,
    select_ending,
    select_next_link,
)


def _state(**overrides) -> dict:
    state = {
        "resolved_nodes": [],
        "failed_nodes": [],
        "clues": [],
        "flags": [],
        "node_outcomes": {},
    }
    state.update(overrides)
    return state


def test_check_state_wins_over_llm_pending_outcome() -> None:
    assert resolve_outcome(requested="pending", check_states=["success"]) == "success"
    assert (
        resolve_outcome(requested="success", check_states=["critical_failure"])
        == "critical_failure"
    )
    # 没有真实检定时才采用调用方给的 outcome。
    assert resolve_outcome(requested="success", check_states=[]) == "success"
    assert resolve_outcome(requested="pending", check_states=[]) == "auto"


def test_legacy_and_new_conditions_match() -> None:
    state = _state(
        resolved_nodes=["kn_01", "kn_02"],
        failed_nodes=["kn_02"],
        clues=["clue_01"],
        flags=["route_ally"],
        node_outcomes={"kn_01": "success", "kn_02": "failure"},
    )

    assert condition_matches("kn_01_resolved", state)
    assert condition_matches("resolved:kn_02", state)
    assert condition_matches("kn_02_failed", state)
    assert condition_matches("failed:kn_02", state)
    assert condition_matches("clue:clue_01", state)
    assert condition_matches("clues>=1", state)
    assert condition_matches("flag:route_ally", state)
    assert condition_matches("outcome:failure", state, "failure")
    assert condition_matches({"all": ["resolved:kn_01", "clue:clue_01"]}, state)
    assert condition_matches({"any": ["flag:missing", "clue:clue_01"]}, state)
    assert not condition_matches({"not": "resolved:kn_01"}, state)
    assert not condition_matches("kn_03_resolved", state)


def test_keyword_link_beats_default_link() -> None:
    node = {
        "id": "kn_01",
        "links": [
            {"to": "kn_02", "condition": "kn_01_resolved", "kind": "clue"},
            {
                "to": "kn_02b",
                "condition": "kn_01_resolved",
                "kind": "social",
                "keywords": ["后门", "脚印"],
            },
        ],
    }
    state = _state(resolved_nodes=["kn_01"])

    assert select_next_link(node, state, "success", "我调查铁门")["to"] == "kn_02"
    assert (
        select_next_link(node, state, "success", "我绕到后门看脚印")["to"] == "kn_02b"
    )


def test_outcome_branch_can_route_failure_differently() -> None:
    node = {
        "id": "kn_02",
        "links": [
            {
                "to": "kn_03a",
                "condition": "outcome:success",
                "kind": "clue",
            },
            {
                "to": "kn_03b",
                "condition": "outcome:failure",
                "kind": "clue",
            },
        ],
    }
    state = _state()

    assert select_next_link(node, state, "success", "")["to"] == "kn_03a"
    assert select_next_link(node, state, "critical_failure", "")["to"] == "kn_03b"


def test_ending_uses_player_choice_before_default() -> None:
    run_sheet = {
        "endings": [
            {
                "id": "ending_escape",
                "keywords": ["逃", "离开"],
                "summary": "你离开了。",
            },
            {
                "id": "ending_true",
                "condition": {"all": ["outcome:success", "clues>=4"]},
                "summary": "你封印了它。",
            },
            {
                "id": "ending_cost",
                "condition": "outcome:success",
                "default": True,
                "summary": "你付出了代价。",
            },
        ]
    }
    state = _state(clues=["c1", "c2", "c3", "c4"])

    assert (
        select_ending(run_sheet, state, "success", "我转身逃跑")["id"]
        == "ending_escape"
    )
    assert select_ending(run_sheet, state, "success", "我封印它")["id"] == "ending_true"
    assert (
        select_ending(run_sheet, _state(clues=["c1"]), "success", "")["id"]
        == "ending_cost"
    )


def test_record_resolution_writes_flags_and_failures() -> None:
    node = {
        "id": "kn_02",
        "flags_by_outcome": {
            "success": ["route_ally"],
            "failure": ["route_ally_cost"],
        },
    }
    state = record_resolution(_state(), node, "failure")

    assert state["resolved_nodes"] == ["kn_02"]
    assert state["failed_nodes"] == ["kn_02"]
    assert state["node_outcomes"]["kn_02"] == "failure"
    assert state["flags"] == ["route_ally_cost"]
