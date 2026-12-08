from app.application.game_service import GameService
from app.application.intent_classifier import (
    IntentResult,
    all_intent_labels,
    is_known_intent_label,
)
from app.application.intent_registry import category_ids, load_categories
from app.infrastructure.llm.base import LLMResult
from app.infrastructure.llm.openai_compat import _phase_instruction


def test_registry_contains_shadow_candidates() -> None:
    ids = {item["id"] for item in load_categories()}
    assert {"ritual_sabotage", "meta_spoiler"} <= ids
    assert {"ritual_sabotage", "meta_spoiler"} <= set(category_ids())


def test_shadow_labels_are_known() -> None:
    assert "ritual_sabotage" in all_intent_labels()
    assert is_known_intent_label("ritual_sabotage")
    assert not is_known_intent_label("does_not_exist")


def test_plan_prompt_lists_shadow_labels() -> None:
    instruction = _phase_instruction({"phase": "plan"})

    assert "ritual_sabotage" in instruction
    assert "meta_spoiler" in instruction
    assert "阻止钟声仪式" in instruction
    assert "元游戏剧透请求" in instruction


def test_shadow_label_keeps_full_tool_catalog(monkeypatch) -> None:
    import app.infrastructure.llm.openai_compat as compat

    monkeypatch.setattr(compat, "active_tool_hints", lambda label: None)

    assert (
        compat._catalog_intent(
            {"player_intent": {"label": "ritual_sabotage", "confidence": 0.9}}
        )
        == ""
    )


def test_active_category_uses_registry_tool_hints(monkeypatch) -> None:
    import app.infrastructure.llm.openai_compat as compat

    def fake_hints(label: str):
        if label == "ritual_sabotage":
            return ("check", "attack", "resolve_node")
        return None

    monkeypatch.setattr(compat, "active_tool_hints", fake_hints)

    assert (
        compat._catalog_intent(
            {"player_intent": {"label": "ritual_sabotage", "confidence": 0.9}}
        )
        == "ritual_sabotage"
    )
    assert compat._tool_in_intent_scope("coc_check", "ritual_sabotage") is True
    assert compat._tool_in_intent_scope("resolve_node", "ritual_sabotage") is True
    assert compat._tool_in_intent_scope("npc_talk", "ritual_sabotage") is False


def test_resolve_intent_hint_accepts_shadow_label() -> None:
    resolved, source = GameService._resolve_intent_hint(
        IntentResult(label="unclassified", confidence=0.2),
        LLMResult(
            narration="",
            meta={
                "intent_hint": {
                    "label": "ritual_sabotage",
                    "confidence": 0.9,
                }
            },
        ),
    )

    assert resolved.label == "ritual_sabotage"
    assert source == "llm"
