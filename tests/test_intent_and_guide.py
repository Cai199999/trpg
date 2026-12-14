from app.application.guide_policy import (
    choose_guidance_action,
    choose_guide_strategy,
    consequence_available,
    hint_text_for,
    pick_guidance_npc,
    render_guidance_action,
)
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
    assert result.label == "unclassified"
    assert result.signals == []


def test_intent_classifier_empty_input() -> None:
    result = classify_intent("   ")
    assert result.label == "unclassified"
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


def test_guidance_action_routing_follows_info_npc_consequence() -> None:
    assert choose_guidance_action("standard", npc_available=True) == "info"
    assert choose_guidance_action("spotlight", npc_available=True) == "npc"
    assert choose_guidance_action("spotlight", npc_available=False) == "info"
    assert (
        choose_guidance_action(
            "escalate", npc_available=True, consequence_available=True
        )
        == "consequence"
    )
    assert (
        choose_guidance_action(
            "escalate", npc_available=True, consequence_available=False
        )
        == "npc"
    )


def test_pick_npc_prefers_highest_trust() -> None:
    run_sheet = {
        "npcs": [
            {"id": "a", "name": "守塔人"},
            {"id": "b", "name": "市长"},
        ]
    }
    assert pick_guidance_npc(run_sheet, {})["id"] == "a"
    assert pick_guidance_npc(run_sheet, {"npc_trust": {"b": 3}})["id"] == "b"
    assert pick_guidance_npc({}, {}) is None


def test_render_guidance_action() -> None:
    node = {"guidance": {"hardcore": "钟声会带走你的名字"}}
    npc = {"id": "keeper", "name": "守塔人"}
    info = render_guidance_action("info", "去仓库找撬棍")
    assert info.startswith("你注意到")
    assert "你们准备先确认这一点吗" in info
    assert "守塔人" in render_guidance_action("npc", "去仓库找撬棍", npc=npc)
    assert "钟声会带走" in render_guidance_action("consequence", "whatever", node=node)
    assert consequence_available(node) is True
    assert consequence_available({"guidance": {}}) is False


def test_game_master_label_by_ruleset() -> None:
    from app.infrastructure.llm.openai_compat import _gm_label

    assert _gm_label({"ruleset": {"id": "coc7e"}}) == "KP"
    assert _gm_label({"ruleset": {"id": "dnd5e_srd"}}) == "DM"
    assert _gm_label({"ruleset": {"id": "custom_d100"}}) == "GM"


def test_plan_prompt_asks_secret_decision_on_node_advance() -> None:
    from app.infrastructure.llm.openai_compat import _phase_instruction

    text = _phase_instruction({"phase": "plan", "ruleset": {"id": "coc7e"}})
    assert "open_secret_thread" in text
    assert "下一节点" in text
    assert "做决定" in text


def test_unclassified_intent_keeps_full_tool_catalog() -> None:
    from app.infrastructure.llm.openai_compat import _catalog_intent

    # unclassified 是一等类别：不裁剪工具，不参与路由限制。
    assert (
        _catalog_intent(
            {"player_intent": {"label": "unclassified", "confidence": 0.95}}
        )
        == ""
    )
