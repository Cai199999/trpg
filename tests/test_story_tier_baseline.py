"""四档故事飞轮基线脚本与 Agent 基线聚合的确定性测试。"""

from __future__ import annotations

from scripts.agent_flywheel_baseline import (
    summarize_ai_player_rooms,
    summarize_kp_rooms,
)
from scripts.story_tier_baseline import (
    TIER_MAX_TURNS,
    choose_action,
    room_leaks,
    select_premise,
)


def test_tier_baseline_helpers_select_available_ending_and_premises() -> None:
    sheet = {
        "key_nodes": [{"id": "kn_01", "title": "钟楼", "links": []}],
        "endings": [
            {
                "id": "ending_escape",
                "choice": "escape",
                "choice_label": "逃离钟楼",
                "summary": "成功逃离",
                "condition": None,
            }
        ],
    }
    action, choice = choose_action(sheet, {"current_node_id": "kn_01"}, 0)
    assert choice == "escape"
    assert "逃离钟楼" in action
    # 非终局节点走场景调查模板。
    sheet["key_nodes"][0]["links"] = [{"to": "kn_02"}]
    action2, choice2 = choose_action(sheet, {"current_node_id": "kn_01"}, 0)
    assert choice2 is None
    assert "钟楼" in action2
    assert TIER_MAX_TURNS["story_long"] > TIER_MAX_TURNS["story_30"]
    assert select_premise("story_30", 0)
    assert select_premise("story_45", 1)


def test_tier_baseline_room_leaks_detects_visible_secret() -> None:
    run_sheet = {
        "npcs": [{"secret": "镇长是凶手"}],
        "key_nodes": [{"id": "kn_01"}],
        "endings": [{"summary": "所有人都活着"}],
    }
    clean_events = [
        {"type": "narrative.completed", "channel": "table", "visibility": "table", "payload": {"text": "雨夜古堡"}},
        {"type": "agent.tool_call", "channel": "dm", "visibility": "dm", "payload": {"node_id": "kn_01", "secret": "镇长是凶手"}},
    ]
    assert room_leaks(clean_events, run_sheet, {}) == {
        "secret_leaks": [],
        "secret_line_leaks": [],
        "node_leaks": [],
        "ending_leaks": [],
        "dm_leaks": [],
    }
    leaked = [
        {"type": "narrative.completed", "channel": "table", "visibility": "table", "payload": {"text": "镇长是凶手，kn_01，所有人都活着"}}
    ]
    result = room_leaks(leaked, run_sheet, {})
    assert "镇长是凶手" in result["secret_leaks"]
    assert "kn_01" in result["node_leaks"]
    assert "所有人都活着" in result["ending_leaks"]


def test_agent_baseline_aggregation_splits_kp_and_ai_player() -> None:
    rooms = [
        {
            "completed": True,
            "errors": 0,
            "required_fact_recall_avg": 1.0,
            "clue_source_visibility_avg": 1.0,
            "story_review_ok": True,
            "story_review_error_count": 0,
            "story_review_warning_count": 1,
            "collaboration": {
                "gm_assist_queries": 2,
                "gm_assist_adopted": 1,
                "feedback": {
                    "by_agent": {
                        "kp_agent": {"total": 1, "up": 1, "down": 0, "helpful_rate": 1.0},
                        "ai_player_agent": {"total": 2, "up": 1, "down": 1, "helpful_rate": 0.5},
                    }
                },
                "ai_proposals": {"accepted": 2, "rejected": 1, "pending": 0, "expired": 0},
                "ai_player_messages": 5,
                "ai_proposal_messages": 3,
            },
            "agent_flywheels": {
                "kp_agent": {"score": 0.9},
                "ai_player_agent": {"score": 0.8},
            },
        }
    ]
    kp = summarize_kp_rooms(rooms)
    assert kp["samples"] == 1
    assert kp["story_review_ok_rate"] == 1.0
    assert kp["gm_assist_adoption_rate"] == 0.5
    assert kp["feedback"]["helpful_rate"] == 1.0
    assert kp["score_avg"] == 0.9
    ai = summarize_ai_player_rooms(rooms)
    assert ai["ai_proposals"]["total"] == 3
    assert ai["acceptance_rate"] == 0.667
    assert ai["resolution_rate"] == 1.0
    assert ai["ai_player_messages"] == 5
    assert ai["feedback"]["helpful_rate"] == 0.5
    assert ai["score_avg"] == 0.8
    assert ai["role_consistency_diagnosis"]["status"] == "not_collected"


def test_action_failure_detects_quota_and_fallback_events() -> None:
    from scripts.story_tier_baseline import action_failure_from_events

    assert action_failure_from_events([]) == ""
    err = action_failure_from_events(
        [
            {
                "type": "llm.fallback",
                "payload": {
                    "error_kind": "quota",
                    "plan_error": "402 Payment Required",
                },
            }
        ]
    )
    assert "quota" in err and "402" in err
    err2 = action_failure_from_events(
        [{"type": "turn.invalid", "payload": {"reason": "empty"}}]
    )
    assert err2.startswith("turn.invalid")
    err3 = action_failure_from_events(
        [
            {
                "type": "system.message",
                "payload": {"error_kind": "quota", "text": "模型额度不足"},
            }
        ]
    )
    assert err3.startswith("quota")
