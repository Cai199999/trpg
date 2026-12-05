from app.application.guide_policy import choose_guide_strategy, hint_text_for
from app.application.intent_classifier import classify_intent


def test_intent_classifier_covers_common_action_types() -> None:
    cases = {
        "我举枪射击那个黑影": "combat",
        "我检查书桌上的日记": "investigate",
        "我试图说服守塔人": "social",
        "我前往钟楼": "move",
        "我潜行绕过守卫": "skill",
        "我点燃煤油灯": "item",
        "我在原地等待": "rest",
    }
    for text, expected in cases.items():
        result = classify_intent(text)
        assert result.label == expected, (text, result)
        assert 0 < result.confidence <= 0.95


def test_intent_classifier_uses_successful_tool_signal() -> None:
    result = classify_intent(
        "我上前一步",
        planned_tools=[
            {
                "tool": "check",
                "args": {"kind": "attack", "skill": "fighting"},
            }
        ],
        tool_results=[{"tool": "check", "ok": True, "result": {}}],
    )
    assert result.label == "combat"
    assert "tool:check" in result.signals


def test_intent_classifier_ignores_failed_tool_signal() -> None:
    result = classify_intent(
        "我上前一步",
        planned_tools=[
            {
                "tool": "check",
                "args": {"kind": "attack", "skill": "fighting"},
            }
        ],
        tool_results=[{"tool": "check", "ok": False, "error": "非法参数"}],
    )
    assert result.label == "other"
    assert result.signals == []


def test_intent_classifier_empty_input() -> None:
    result = classify_intent("   ")
    assert result.label == "other"
    assert result.confidence == 0.0


def test_guide_strategy_escalates_then_stops() -> None:
    assert [choose_guide_strategy(attempt) for attempt in range(0, 5)] == [
        "standard",
        "story",
        "spotlight",
        "escalate",
        "escalate",
    ]
    assert choose_guide_strategy(0, has_pending_hint=True) == "nudge"


def test_guide_hint_text_uses_existing_content() -> None:
    node = {
        "title": "地下室铁门",
        "guidance": {
            "standard": "铁门锈死了，需要力量或工具。",
            "story": "仓库里有撬棍，或者用力量硬推。",
            "hardcore": "只有一次机会，失败会惊动下面的东西。",
        },
    }
    assert hint_text_for(node, "standard").startswith("铁门锈死")
    assert hint_text_for(node, "story").startswith("仓库里")
    assert hint_text_for(node, "spotlight").startswith("当前目标是「地下室铁门」")
    assert hint_text_for(node, "escalate").startswith("只有一次机会")
    assert (
        hint_text_for(node, "nudge", pending_text="你可以先找撬棍") == "你可以先找撬棍"
    )
