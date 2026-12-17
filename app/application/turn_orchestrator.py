"""对局主持 Agent 的回合编排辅助服务（Stage 3 拆分）。

负责：意图预分类/缓存/LLM hint 合并，以及行动者与角色卡选择。
"""

from __future__ import annotations

import time
from typing import Any

from app.application.intent_classifier import (
    IntentResult,
    is_known_intent_label,
    normalize_intent_label,
)
from app.application.intent_classifier_llm import LlmIntentClassifier
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import RoomMember


class TurnOrchestrator:
    def __init__(
        self,
        repo: Any,
        *,
        intent_preclassifier: Any = None,
    ) -> None:
        self.repo = repo
        self.intent_preclassifier = intent_preclassifier or LlmIntentClassifier()
        # 房间级软缓存：上一轮 LLM hint，仅用于补强提示裁剪，不落库。
        self.intent_cache: dict[int, dict[str, Any]] = {}

    @staticmethod
    def text_similarity(left: str, right: str) -> float:
        def grams(text: str) -> set[str]:
            chars = [char for char in str(text or "").lower() if char.isalnum()]
            return {
                "".join(chars[index : index + 2]) for index in range(len(chars) - 1)
            }

        first = grams(left)
        second = grams(right)
        if not first or not second:
            return 0.0
        return len(first & second) / min(len(first), len(second))

    def cached_plan_intent(
        self, room_id: int, rule_intent: IntentResult, text: str = ""
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        rule_payload = rule_intent.to_payload()
        cached = self.intent_cache.get(room_id)
        if not cached:
            return rule_payload, {"used": False, "source": "empty"}
        if time.monotonic() - float(cached.get("at") or 0.0) > float(
            settings.intent_cache_ttl_seconds
        ):
            self.intent_cache.pop(room_id, None)
            return rule_payload, {"used": False, "source": "expired"}
        if rule_intent.confidence >= 0.5 and rule_intent.label != "unclassified":
            return rule_payload, {"used": False, "source": "rule_confident"}
        cached_label = str(cached.get("label") or "")
        if cached_label != rule_intent.label:
            if rule_intent.label != "unclassified":
                return rule_payload, {"used": False, "source": "label_mismatch"}
            similarity = self.text_similarity(text, str(cached.get("text") or ""))
            if similarity < 0.3:
                return rule_payload, {
                    "used": False,
                    "source": "low_similarity",
                    "similarity": round(similarity, 2),
                }
        if not is_known_intent_label(cached_label):
            return rule_payload, {"used": False, "source": "invalid_cache"}
        confidence = max(
            float(rule_intent.confidence),
            float(cached.get("confidence") or 0.0),
        )
        return (
            {
                "label": cached_label,
                "confidence": round(confidence, 2),
                "signals": [*rule_intent.signals, "llm_cache"],
                "alternatives": rule_intent.alternatives,
            },
            {
                "used": True,
                "source": "llm_cache",
                "label": cached_label,
                "confidence": round(confidence, 2),
            },
        )

    def remember_intent(
        self, room_id: int, intent: IntentResult, source: str, text: str = ""
    ) -> None:
        if source not in {"llm", "llm_pre"}:
            return
        if not is_known_intent_label(intent.label):
            return
        self.intent_cache[room_id] = {
            "label": intent.label,
            "confidence": float(intent.confidence),
            "source": source,
            "text": str(text or ""),
            "at": time.monotonic(),
        }

    def preclassify_intent(
        self, text: str, rule_intent: IntentResult
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if not settings.intent_preclassify_enabled:
            return rule_intent.to_payload(), {"used": False, "source": "disabled"}
        hint = self.intent_preclassifier.classify(text)
        if not isinstance(hint, dict):
            return rule_intent.to_payload(), {
                "used": False,
                "source": "unavailable",
            }
        label = normalize_intent_label(hint.get("label"))
        if not is_known_intent_label(label):
            label = "unclassified"
        try:
            confidence = float(hint.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))
        meta = {
            "used": False,
            "source": "low_confidence",
            "label": label,
            "confidence": round(confidence, 2),
            "latency_ms": float(hint.get("latency_ms") or 0.0),
            "total_tokens": int((hint.get("usage") or {}).get("total_tokens") or 0),
        }
        if confidence < settings.intent_preclassify_min_confidence:
            return rule_intent.to_payload(), meta
        meta["used"] = True
        meta["source"] = "llm_pre"
        return (
            {
                "label": label,
                "confidence": round(confidence, 2),
                "signals": ["llm_pre"],
                "alternatives": [],
            },
            meta,
        )

    @staticmethod
    def resolve_intent_hint(
        rule_intent: IntentResult, plan: Any
    ) -> tuple[IntentResult, str]:
        hint = (plan.meta or {}).get("intent_hint") if plan else None
        if not isinstance(hint, dict):
            return rule_intent, "rule"
        label = str(hint.get("label") or "").strip()
        if not label:
            return rule_intent, "rule"
        if not is_known_intent_label(label):
            label = "unclassified"
        try:
            confidence = float(hint.get("confidence") or 0.0)
        except (TypeError, ValueError):
            confidence = 0.0
        confidence = max(0.0, min(1.0, confidence))
        signals = [f"llm:{label}"]
        if hint.get("novelty"):
            signals.append("llm:novelty")
        return (
            IntentResult(
                label=label,
                confidence=round(confidence, 2),
                signals=signals,
            ),
            "llm",
        )

    def select_action_member(
        self,
        session: Any,
        room: Any,
        profile_id: int | None,
        member_id: int | None = None,
    ) -> Any:
        if member_id is not None:
            member = session.get(RoomMember, int(member_id))
            if member is None or member.room_id != room.id:
                raise GameError("MEMBER_NOT_FOUND", "找不到行动成员", 404)
            return member
        return self.select_member(session, room, profile_id)

    def select_member(
        self, session: Any, room: Any, profile_id: int | None
    ) -> Any:
        if profile_id is not None:
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            return member
        member = self.repo.get_member(session, room.id)
        if member is None:
            raise GameError("MEMBER_NOT_FOUND", "找不到房间成员", 404)
        return member

    def member_character(self, session: Any, room: Any, member: Any) -> Any:
        character = self.repo.get_room_character_for_member(
            session, room.id, member.id
        )
        if character is None:
            raise GameError("ROOM_STATE_INVALID", "房间角色不完整", 409)
        return character
