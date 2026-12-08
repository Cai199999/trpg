import time

from sqlalchemy import select

from app.application.game_service import GameService
from app.application.intent_classifier import IntentResult
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.config import settings
from app.infrastructure.db.models import TurnSnapshot
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


class FakePreclassifier:
    def __init__(self, hint: dict | None) -> None:
        self.hint = hint
        self.calls = 0

    def classify(self, action: str) -> dict | None:
        self.calls += 1
        return self.hint


class HintLLM:
    def __init__(self, hint: dict) -> None:
        self.hint = hint

    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(
                narration="",
                tool_calls=[],
                meta={"intent_hint": self.hint},
            )
        return LLMResult(narration="你听见钟楼里传来一声闷响。")


class NoHintLLM:
    def respond(self, context: dict) -> LLMResult:
        if context.get("phase") == "plan":
            return LLMResult(narration="", tool_calls=[])
        return LLMResult(narration="你听见钟楼里传来一声闷响。")


def _coc_room() -> tuple[int, dict]:
    profile = next(
        item for item in ProfileService().ensure_profiles() if item["slot"] == "coc"
    )
    room_id = RoomService().create_room(
        RoomCreateSpec(
            profile_id=profile["id"],
            ruleset_id="coc7e",
            content_pack_id="core_coc7e",
            module_id="the_thirteenth_bell",
            character={"source": "pregen", "id": "reporter"},
        )
    )
    return room_id, profile


def test_llm_intent_hint_wins_over_rule_label() -> None:
    room_id, profile = _coc_room()
    service = GameService(
        llm=HintLLM(
            {
                "label": "social",
                "confidence": 0.9,
                "novelty": False,
                "rationale": "玩家在和旅店老板聊天",
            }
        )
    )
    service.start(room_id, profile_id=profile["id"])

    service.act(room_id, "我观察四周", profile_id=profile["id"])

    with db_session() as db:
        snapshot = db.scalars(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id)
            .order_by(TurnSnapshot.id.desc())
        ).first()
    assert snapshot is not None
    payload = dict(snapshot.payload_json or {})
    assert payload["intent_label"] == "social"
    assert payload["intent_source"] == "llm"


def test_unknown_intent_hint_becomes_unclassified() -> None:
    rule = IntentResult(label="investigate", confidence=0.6)
    resolved, source = GameService._resolve_intent_hint(
        rule,
        LLMResult(
            narration="",
            meta={
                "intent_hint": {
                    "label": "imagination",
                    "confidence": 0.8,
                    "novelty": True,
                }
            },
        ),
    )

    assert resolved.label == "unclassified"
    assert source == "llm"
    assert "llm:novelty" in resolved.signals


def test_missing_intent_hint_falls_back_to_rule() -> None:
    rule = IntentResult(label="investigate", confidence=0.6)
    resolved, source = GameService._resolve_intent_hint(rule, LLMResult(narration=""))

    assert resolved is rule
    assert source == "rule"


def test_preclassifier_disabled_uses_rule(monkeypatch) -> None:
    monkeypatch.setattr(settings, "intent_preclassify_enabled", False)
    rule = IntentResult(label="investigate", confidence=0.6)
    service = GameService(
        intent_preclassifier=FakePreclassifier({"label": "social", "confidence": 0.9})
    )

    payload, meta = service._preclassify_intent("我观察四周", rule)

    assert payload["label"] == "investigate"
    assert meta["used"] is False
    assert meta["source"] == "disabled"


def test_preclassifier_known_label_is_used(monkeypatch) -> None:
    monkeypatch.setattr(settings, "intent_preclassify_enabled", True)
    rule = IntentResult(label="unclassified", confidence=0.2)
    service = GameService(
        intent_preclassifier=FakePreclassifier(
            {
                "label": "social",
                "confidence": 0.9,
                "latency_ms": 12.5,
                "usage": {"total_tokens": 30},
            }
        )
    )

    payload, meta = service._preclassify_intent("我和老板聊天", rule)

    assert payload["label"] == "social"
    assert meta["used"] is True
    assert meta["source"] == "llm_pre"
    assert meta["latency_ms"] == 12.5
    assert meta["total_tokens"] == 30


def test_preclassifier_low_confidence_falls_back(monkeypatch) -> None:
    monkeypatch.setattr(settings, "intent_preclassify_enabled", True)
    rule = IntentResult(label="investigate", confidence=0.6)
    service = GameService(
        intent_preclassifier=FakePreclassifier({"label": "social", "confidence": 0.3})
    )

    payload, meta = service._preclassify_intent("我观察四周", rule)

    assert payload["label"] == "investigate"
    assert meta["used"] is False
    assert meta["source"] == "low_confidence"


def test_preclassifier_unknown_label_becomes_unclassified(monkeypatch) -> None:
    monkeypatch.setattr(settings, "intent_preclassify_enabled", True)
    rule = IntentResult(label="investigate", confidence=0.6)
    service = GameService(
        intent_preclassifier=FakePreclassifier(
            {"label": "imagination", "confidence": 0.9}
        )
    )

    payload, meta = service._preclassify_intent("我做一件没人想过的事", rule)

    assert payload["label"] == "unclassified"
    assert meta["used"] is True


def test_preclassifier_source_is_recorded_in_snapshot(monkeypatch) -> None:
    monkeypatch.setattr(settings, "intent_preclassify_enabled", True)
    room_id, profile = _coc_room()
    service = GameService(
        llm=NoHintLLM(),
        intent_preclassifier=FakePreclassifier(
            {
                "label": "social",
                "confidence": 0.9,
                "latency_ms": 5.0,
                "usage": {"total_tokens": 10},
            }
        ),
    )
    service.start(room_id, profile_id=profile["id"])

    service.act(room_id, "我观察四周", profile_id=profile["id"])

    with db_session() as db:
        snapshot = db.scalars(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id)
            .order_by(TurnSnapshot.id.desc())
        ).first()
    assert snapshot is not None
    payload = dict(snapshot.payload_json or {})
    assert payload["intent_label"] == "social"
    assert payload["intent_source"] == "llm_pre"
    assert (payload.get("extra") or {}).get("intent_pre", {}).get("used") is True


def test_second_turn_uses_cached_llm_hint() -> None:
    room_id, profile = _coc_room()
    service = GameService(
        llm=HintLLM(
            {
                "label": "investigate",
                "confidence": 0.9,
                "novelty": False,
                "rationale": "调查",
            }
        )
    )
    service.start(room_id, profile_id=profile["id"])
    service.act(room_id, "我调查四周", profile_id=profile["id"])

    service.act(room_id, "我看", profile_id=profile["id"])

    with db_session() as db:
        snapshot = db.scalars(
            select(TurnSnapshot)
            .where(TurnSnapshot.room_id == room_id)
            .order_by(TurnSnapshot.id.desc())
        ).first()
    assert snapshot is not None
    payload = dict(snapshot.payload_json or {})
    cache = (payload.get("extra") or {}).get("intent_cache") or {}
    assert cache.get("used") is True
    assert cache.get("source") == "llm_cache"


def test_intent_cache_boosts_weak_rule_label() -> None:
    service = GameService()
    service._intent_cache[1] = {
        "label": "investigate",
        "confidence": 0.9,
        "at": time.monotonic(),
    }

    payload, meta = service._cached_plan_intent(
        1, IntentResult(label="investigate", confidence=0.45)
    )

    assert payload["confidence"] == 0.9
    assert "llm_cache" in payload["signals"]
    assert meta["used"] is True


def test_intent_cache_ignores_mismatch_and_confident_rule() -> None:
    service = GameService()
    service._intent_cache[1] = {
        "label": "social",
        "confidence": 0.9,
        "at": time.monotonic(),
    }
    payload, meta = service._cached_plan_intent(
        1, IntentResult(label="investigate", confidence=0.3)
    )
    assert payload["label"] == "investigate"
    assert meta["used"] is False
    assert meta["source"] == "label_mismatch"

    service._intent_cache[1] = {
        "label": "investigate",
        "confidence": 0.9,
        "at": time.monotonic(),
    }
    _, meta = service._cached_plan_intent(
        1, IntentResult(label="investigate", confidence=0.6)
    )
    assert meta["used"] is False
    assert meta["source"] == "rule_confident"


def test_intent_cache_uses_similar_unclassified_action() -> None:
    service = GameService()
    service._intent_cache[1] = {
        "label": "investigate",
        "confidence": 0.9,
        "text": "我调查钟楼门上的抓痕",
        "at": time.monotonic(),
    }
    rule = IntentResult(label="unclassified", confidence=0.2)

    payload, meta = service._cached_plan_intent(1, rule, "我再看看钟楼门上的抓痕")
    assert payload["label"] == "investigate"
    assert meta["used"] is True

    _, meta = service._cached_plan_intent(1, rule, "我向老板点了一杯酒")
    assert meta["used"] is False
    assert meta["source"] == "low_similarity"


def test_intent_cache_expires() -> None:
    service = GameService()
    service._intent_cache[1] = {
        "label": "investigate",
        "confidence": 0.9,
        "at": time.monotonic() - 9999,
    }

    _, meta = service._cached_plan_intent(
        1, IntentResult(label="investigate", confidence=0.3)
    )

    assert meta["used"] is False
    assert meta["source"] == "expired"
