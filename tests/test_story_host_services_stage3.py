"""Stage 3：对局主持 Agent 职责拆分的服务委托与独立能力回归。"""

from __future__ import annotations

from app.application.game_service import GameService
from app.application.host_plan_service import HostPlanService
from app.application.narration_service import NarrationService
from app.application.node_resolution_service import NodeResolutionService
from app.application.turn_orchestrator import TurnOrchestrator
from app.domain.rulesets.models import CheckRequest
from app.rulesets.coc7e.checks import is_success, roll_d100, success_level


def test_game_service_delegates_host_services() -> None:
    service = GameService()
    assert isinstance(service.host_plan, HostPlanService)
    assert isinstance(service.turn_orchestrator, TurnOrchestrator)
    assert isinstance(service.narration_service, NarrationService)
    assert isinstance(service.node_resolution, NodeResolutionService)
    assert service._intent_cache is service.turn_orchestrator.intent_cache
    assert service.narration_service.narration_guard is service.narration_guard


def test_host_plan_and_narration_service_core_helpers() -> None:
    service = GameService()
    assert service._should_retry_plan(
        [{"tool": "coc_check", "ok": False, "error": "未知属性"}]
    ) is True
    assert service._should_retry_plan(
        [{"tool": "coc_check", "ok": True, "error": None}]
    ) is False
    hint = service._plan_retry_hint(
        [{"tool": "coc_check", "error": "未知属性"}]
    )
    assert "上一轮工具调用全部失败" in hint
    assert "未知属性" in hint

    normalized = service._normalize_known_phrases(
        "旧灯塔的潮声不对",
        {"phrase_aliases": [{"canonical": "旧灯塔", "aliases": ["老灯塔"]}]},
    )
    assert normalized == "旧灯塔的潮声不对"
    text, trailing = service._split_trailing_hint("你推开门。你可以检查左边或者右边。")
    assert "你可以检查" in str(trailing)
    assert "你可以检查" not in text


def test_turn_orchestrator_intent_and_node_service_helpers() -> None:
    from app.application.intent_classifier import IntentResult
    from app.infrastructure.llm.base import LLMResult

    resolved, source = GameService._resolve_intent_hint(
        IntentResult(label="investigate", confidence=0.6),
        LLMResult(narration="", meta={"intent_hint": {"label": "social", "confidence": 0.8}}),
    )
    assert resolved.label == "social"
    assert source == "llm"

    service = GameService()
    node = {
        "id": "kn_01",
        "title": "灯塔入口",
        "required_facts": [],
        "recommended_capabilities": [
            {"any_of": [{"skill": "spot_hidden"}]}
        ],
        "links": [{"to": "kn_02"}],
    }
    tool_results = [
        {
            "ok": True,
            "result": {
                "state": "success",
                "kind": "skill",
                "skill": "spot_hidden",
            },
        }
    ]
    assert service._node_check_relevant(node, tool_results) is True
    assert service._node_check_relevant(
        {**node, "recommended_capabilities": [{"any_of": [{"skill": "listen"}]}]},
        tool_results,
    ) is False
    assert service._action_mentions_node("我检查灯塔入口的门", node) is True
    assert service._action_mentions_node("我去找船", node) is False
