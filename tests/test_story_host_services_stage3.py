"""Stage 3：对局主持 Agent 职责拆分的服务委托与独立能力回归。"""

from __future__ import annotations

from app.application.action_turn_service import ActionTurnService
from app.application.action_turn_service import (
    _room_action_lock as action_turn_room_action_lock,
)
from app.application.game_service import (
    GameService,
    _room_action_lock,
)
from app.application.guidance_coordinator import GuidanceCoordinator
from app.application.host_plan_service import HostPlanService
from app.application.narration_service import NarrationService
from app.application.node_resolution_service import NodeResolutionService
from app.application.turn_orchestrator import TurnOrchestrator
from app.application.turn_settlement_service import TurnSettlementService
from app.domain.rulesets.models import CheckRequest
from app.rulesets.coc7e.checks import is_success, roll_d100, success_level


def test_game_service_delegates_host_services() -> None:
    service = GameService()
    assert isinstance(service.host_plan, HostPlanService)
    assert isinstance(service.turn_orchestrator, TurnOrchestrator)
    assert isinstance(service.narration_service, NarrationService)
    assert isinstance(service.node_resolution, NodeResolutionService)
    assert isinstance(service.turn_settlement, TurnSettlementService)
    assert isinstance(service.guidance, GuidanceCoordinator)
    assert isinstance(service.action_turn, ActionTurnService)
    assert service._intent_cache is service.turn_orchestrator.intent_cache
    assert service.narration_service.narration_guard is service.narration_guard
    assert _room_action_lock is action_turn_room_action_lock
    assert service.action_turn.can_resolve_node == service._can_resolve_node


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


def test_turn_settlement_service_pure_helpers() -> None:
    service = GameService()
    assert service._llm_error_kind("402 Insufficient Balance") == "quota"
    assert "模型额度不足" in service._llm_error_text("quota")
    assert "模组预设开场" in service._llm_error_text("quota", used_preset=True)

    progress = service._turn_progress(
        node_advanced=False,
        ending_reached=False,
        clues_gained=["clue_01"],
        npc_trust_delta=0,
        check_state="success",
        fallback=False,
    )
    assert progress["status"] == "clue"
    assert progress["label"] == "获得线索 ×1"

    state, detail = service._extract_check_state(
        [
            {
                "tool": "coc_check",
                "ok": True,
                "result": {
                    "state": "failure",
                    "kind": "skill",
                    "detail": "侦查失败",
                },
            }
        ]
    )
    assert state == "failure"
    assert detail == "侦查失败"

    trust = service._npc_trust_delta(
        [
            {
                "tool": "npc_talk",
                "ok": True,
                "result": {"trust_before": 2, "trust_after": 5},
            }
        ]
    )
    assert trust == 3

    chain = service._effect_chain_from_tool_results(
        [
            {
                "tool": "coc_check",
                "ok": True,
                "result": {
                    "proposal": {"skill": "spot_hidden"},
                    "verdict": {"state": "success"},
                },
            }
        ]
    )
    assert chain and chain[0]["tool"] == "coc_check"
    assert chain[0]["verdict"]["state"] == "success"


def test_turn_settlement_attempt_memory_and_guidance_fields() -> None:
    service = GameService()
    state: dict = {}
    service._remember_attempt(
        state, "kn_01", "我检查灯塔入口的门", "门锁没有被动过。", True
    )
    assert service._previous_attempt(
        state, "kn_01", "我检查灯塔入口的门"
    ) == "门锁没有被动过。"
    assert service._previous_attempt(state, "kn_01", "我去找船") is None

    fields = service._guide_fields(
        {
            "guide_attempts": {"kn_01": 2},
            "guide_last": {
                "kn_01": {
                    "strategy": "npc",
                    "action": "npc",
                    "npc_id": "npc_01",
                    "at": 12.5,
                    "exhausted": False,
                    "trigger": "stuck",
                }
            },
            "turns_since_progress": 4,
        },
        "kn_01",
    )
    assert fields["strategy"] == "npc"
    assert fields["attempt_count"] == 2
    assert fields["extra"]["turns_since_progress"] == 4


def test_action_turn_service_context_builders() -> None:
    service = GameService()
    ending = service.action_turn.ending_context(
        {"ending_id": "ending_a", "ending_title": "潮声止息"}
    )
    assert ending is not None and ending["id"] == "ending_a"
    assert service.action_turn.ending_context({}) is None

    context: dict = {}
    tool_results = [
        {
            "tool": "resolve_node",
            "ok": True,
            "result": {
                "failure_consequence": "钟声提前响起",
                "needs_choice": True,
                "terminal_wait": {"reason": "choice"},
                "ending_choices": [{"id": "c1", "text": "留下"}],
            },
        }
    ]
    payload = service.action_turn.apply_resolve_context(context, tool_results)
    assert payload["needs_choice"] is True
    assert context["keeper_consequence"] == "钟声提前响起"
    assert context["ending_choice_required"] is True
    assert context["ending_choices_update"] == [{"id": "c1", "text": "留下"}]

    hook_context: dict = {}
    service.action_turn.apply_hook_followups(
        hook_context,
        [{"event_id": 3, "field": "important_person", "value": "某人", "text": "来信"}],
    )
    assert hook_context["hook_followups"][0]["event_id"] == 3
