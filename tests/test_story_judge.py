import json

from app.application.story_judge_service import (
    DIMENSIONS,
    aggregate_verdicts,
    build_judge_messages,
    judge_pairwise,
    render_story_for_judge,
    structure_summary,
)


def _judge_by_marker(messages: list[dict[str, str]]) -> str:
    user = messages[-1]["content"]
    a_start = user.find("===== 故事 A =====")
    b_start = user.find("===== 故事 B =====")
    story_a = user[a_start:b_start]
    story_b = user[b_start:]
    winner = "A" if "好故事" in story_a else "B" if "好故事" in story_b else "tie"
    dimensions = {item["id"]: winner for item in DIMENSIONS}
    return json.dumps(
        {
            "dimensions": dimensions,
            "overall": winner,
            "reason": "测试裁判",
        },
        ensure_ascii=False,
    )


def _position_biased_judge(messages: list[dict[str, str]]) -> str:
    dimensions = {item["id"]: "A" for item in DIMENSIONS}
    return json.dumps(
        {"dimensions": dimensions, "overall": "A", "reason": "总是选 A"},
        ensure_ascii=False,
    )


def test_render_story_excludes_non_visible_fields() -> None:
    story = {
        "turns": [
            {
                "action": "我检查门厅",
                "narration": ["门厅很安静。"],
                "ai_chat": [{"text": "小心脚下。"}],
                "checks": [{"skill": "spot_hidden", "roll": 1}],
            }
        ],
        "events": [{"type": "check.hidden", "payload": {"secret": "不要给裁判"}}],
    }
    text = render_story_for_judge(story)
    assert "我检查门厅" in text
    assert "门厅很安静" in text
    assert "spot_hidden" not in text
    assert "不要给裁判" not in text


def test_balanced_judge_agrees_on_better_story() -> None:
    verdict = judge_pairwise(
        _judge_by_marker,
        "这是一个好故事。",
        "这是一个普通故事。",
    )
    assert verdict["overall"] == "A"
    assert verdict["dimensions"]["coherence"] == "A"
    assert len(verdict["votes"]) == 2


def test_balanced_judge_cancels_position_bias() -> None:
    verdict = judge_pairwise(
        _position_biased_judge,
        "故事一",
        "故事二",
    )
    assert verdict["overall"] == "tie"
    assert verdict["dimensions"]["coherence"] == "tie"


def test_aggregate_verdicts_counts_dimensions() -> None:
    verdicts = [
        {"dimensions": {"coherence": "A"}, "overall": "A"},
        {"dimensions": {"coherence": "B"}, "overall": "B"},
        {"dimensions": {"coherence": "tie"}, "overall": "tie"},
    ]
    report = aggregate_verdicts(verdicts)
    assert report["samples"] == 3
    assert report["overall"] == {"A": 1, "B": 1, "tie": 1}
    assert report["dimensions"]["coherence"] == {"A": 1, "B": 1, "tie": 1}
    assert report["overall_a_win_rate"] == 0.333


def test_story_judge_focuses_on_structure_not_style_imitation() -> None:
    story = {
        "turns": [
            {"action": "我检查码头", "narration": ["潮水拍着木桩。"]},
            {"action": "我核对线索", "narration": ["纸页背面有一处涂改。"]},
        ],
        "events": [
            {
                "type": "clue.discovered",
                "payload": {"clue": {"id": "clue_01", "text": "涂改的日期"}},
            },
            {
                "type": "node.resolved",
                "payload": {"node_id": "kn_01", "outcome": "success"},
            },
            {"type": "check.resolved", "payload": {"detail": "检定成功"}},
            {"type": "check.hidden", "payload": {"secret": "不要给裁判"}},
        ],
        "observed": {
            "clues": ["clue_01"],
            "resolved_nodes": ["kn_01"],
            "ending": {"ending_id": "ending_true"},
        },
    }
    summary = structure_summary(story)
    assert summary["turns"] == 2
    assert summary["clues_discovered"] == 1
    assert summary["nodes_resolved"] == 1
    assert summary["checks"] >= 1
    assert summary["ending_id"] == "ending_true"
    rendered = render_story_for_judge(story)
    assert "结构摘要" in rendered
    assert "回合 2" in rendered and "线索 1" in rendered
    assert "不要给裁判" not in rendered
    messages = build_judge_messages("故事A", "故事B")
    system = messages[0]["content"]
    assert "叙事结构" in system
    assert "转折" in system and "线索数量" in system
    assert "账本" in system and "不是文风模仿目标" in system
