from sqlalchemy import select

from app.application.game_service import GameService
from app.application.intent_classifier import IntentResult
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.infrastructure.db.models import TurnSnapshot
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.infrastructure.llm.base import LLMResult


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
