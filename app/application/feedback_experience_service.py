"""把结构化负反馈沉淀为叙事经验候选卡（candidate）。

- 与反馈写入同一 session 事务，失败不阻断反馈主流程；
- 同一维度/模板/约束指纹幂等聚合 occurrences；
- 达到 `experience_auto_validate_min_occurrences` 后 candidate → validated；
- active 仍必须经过归因回归/人工 rollout，不在这里自动激活；
- 不保存玩家评论或消息正文，避免把故事专名/秘密写入跨故事经验卡。
"""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import select

from app.config import settings
from app.domain.agent_feedback import decode_agent_feedback_comment
from app.domain.feedback_experience import (
    agent_feedback_candidate_cards,
    player_feedback_candidate_cards,
)
from app.infrastructure.db.models import Feedback, NarrativeExperience, utcnow
from app.infrastructure.db.session import db_session


def _threshold() -> int:
    return max(
        1,
        int(
            getattr(settings, "experience_auto_validate_min_occurrences", 3) or 3
        ),
    )


def _enabled() -> bool:
    return bool(getattr(settings, "feedback_experience_candidate_enabled", True))


def card_fingerprint(card: dict[str, Any]) -> str:
    principle = str(card.get("principle") or "").strip()
    constraint_text = str(card.get("constraint_text") or "").strip()
    return hashlib.sha256(
        f"{principle} {constraint_text}".strip().encode("utf-8")
    ).hexdigest()[:32]


def _upsert_cards(
    session: Any,
    cards: list[dict[str, Any]],
    *,
    source: str,
    note: str,
    increment_existing: bool = True,
) -> list[dict[str, Any]]:
    if not cards or not _enabled():
        return []
    threshold = _threshold()
    now = utcnow()
    results: list[dict[str, Any]] = []
    for card in cards:
        dimension = str(card.get("dimension") or "narrative_craft")[:48]
        pattern_key = str(card.get("pattern_key") or "")[:96]
        principle = str(card.get("principle") or "").strip()
        constraint_text = str(card.get("constraint_text") or "").strip()
        if not pattern_key or not principle:
            continue
        fingerprint = card_fingerprint(card)
        existing = session.scalar(
            select(NarrativeExperience).where(
                NarrativeExperience.dimension == dimension,
                NarrativeExperience.pattern_key == pattern_key,
                NarrativeExperience.constraint_fingerprint == fingerprint,
            )
        )
        if existing is not None:
            if increment_existing:
                existing.occurrences = int(existing.occurrences or 0) + 1
                existing.updated_at = now
            status = str(existing.status or "")
            if (
                increment_existing
                and status == "candidate"
                and int(existing.occurrences or 0) >= threshold
            ):
                history = list(existing.review_history_json or [])
                history.append(
                    {
                        "from": "candidate",
                        "to": "validated",
                        "note": (
                            f"auto validate: occurrences={existing.occurrences} "
                            f">= {threshold}"
                        ),
                        "at": now.isoformat(),
                    }
                )
                existing.review_history_json = history
                existing.status = "validated"
                status = "validated"
            results.append(
                {
                    "experience_id": existing.id,
                    "dimension": existing.dimension,
                    "pattern_key": existing.pattern_key,
                    "status": status,
                    "occurrences": int(existing.occurrences or 0),
                    "created": False,
                }
            )
            continue
        history = [
            {
                "from": "",
                "to": "candidate",
                "note": f"auto from {note}",
                "at": now.isoformat(),
            }
        ]
        initial_status = "candidate"
        if threshold <= 1:
            initial_status = "validated"
            history.append(
                {
                    "from": "candidate",
                    "to": "validated",
                    "note": "auto validate: threshold=1",
                    "at": now.isoformat(),
                }
            )
        row = NarrativeExperience(
            evaluation_id=None,
            artifact_id=None,
            source=source[:24],
            dimension=dimension,
            pattern_key=pattern_key,
            constraint_fingerprint=fingerprint,
            pattern=str(card.get("pattern") or ""),
            principle=principle,
            constraint_text=constraint_text,
            check_hint=str(card.get("check_hint") or ""),
            occurrences=1,
            status=initial_status,
            review_history_json=history,
            created_at=now,
            updated_at=now,
        )
        session.add(row)
        session.flush()
        results.append(
            {
                "experience_id": row.id,
                "dimension": row.dimension,
                "pattern_key": row.pattern_key,
                "status": row.status,
                "occurrences": int(row.occurrences or 0),
                "created": True,
            }
        )
    return results


def record_player_feedback_candidates(
    session: Any,
    *,
    feedback_id: int | None,
    dimension: str,
    score: int,
    increment_existing: bool = True,
) -> list[dict[str, Any]]:
    try:
        low_score_max = int(
            getattr(settings, "feedback_experience_low_score", 2) or 2
        )
        cards = player_feedback_candidate_cards(
            dimension, score, low_score_max=low_score_max
        )
        return _upsert_cards(
            session,
            cards,
            source="feedback",
            note=f"feedback#{feedback_id or 0}:{dimension}",
            increment_existing=increment_existing,
        )
    except Exception:  # noqa: BLE001 - 经验候选失败不阻断反馈写入
        return []


def record_agent_feedback_candidates(
    session: Any,
    *,
    feedback_id: int | None,
    agent_type: str,
    rating: str,
    reason_tags: list[str] | None,
    increment_existing: bool = True,
) -> list[dict[str, Any]]:
    if str(rating or "").lower() != "down":
        return []
    try:
        cards = agent_feedback_candidate_cards(reason_tags)
        return _upsert_cards(
            session,
            cards,
            source="agent_feedback",
            note=f"agent_feedback#{feedback_id or 0}:{agent_type}",
            increment_existing=increment_existing,
        )
    except Exception:  # noqa: BLE001 - 经验候选失败不阻断反馈写入
        return []


def _feedback_row_cards(row: Feedback) -> tuple[str, list[dict[str, Any]]]:
    dimension = str(row.dimension or "")
    score = int(row.score or 0)
    if (
        dimension == "helpful"
        and str(row.target_type or "") == "message"
        and str(row.target_id or "").startswith("agent:")
        and score == 1
    ):
        decoded = decode_agent_feedback_comment(row.comment)
        return "agent_feedback", agent_feedback_candidate_cards(
            decoded.get("reason_tags")
        )
    low_score_max = int(getattr(settings, "feedback_experience_low_score", 2) or 2)
    return "feedback", player_feedback_candidate_cards(
        dimension, score, low_score_max=low_score_max
    )


def backfill_existing_feedback(*, dry_run: bool = False) -> dict[str, Any]:
    """把历史 Feedback 记录幂等回填为候选经验卡。

    使用同模板历史反馈数量与已有 occurrences 的较大值，不重复累加；
    dry_run 只返回计划，不写库。
    """
    if not _enabled():
        return {
            "schema_version": "feedback_experience_backfill.v1",
            "skipped": True,
            "reason": "feedback_experience_candidate_enabled=false",
            "scanned_feedback": 0,
            "matched_feedback": 0,
            "cards": [],
            "created": 0,
            "updated": 0,
            "validated": 0,
        }
    threshold = _threshold()
    with db_session() as session:
        rows = list(
            session.scalars(select(Feedback).order_by(Feedback.id)).all()
        )
        tally: dict[tuple[str, str, str], dict[str, Any]] = {}
        matched_feedback = 0
        for row in rows:
            source, cards = _feedback_row_cards(row)
            if not cards:
                continue
            matched_feedback += 1
            for card in cards:
                dimension = str(card.get("dimension") or "narrative_craft")[:48]
                pattern_key = str(card.get("pattern_key") or "")[:96]
                fingerprint = card_fingerprint(card)
                key = (dimension, pattern_key, fingerprint)
                slot = tally.setdefault(
                    key,
                    {
                        "card": card,
                        "source": source,
                        "count": 0,
                        "first_feedback_id": row.id,
                    },
                )
                slot["count"] += 1
        results: list[dict[str, Any]] = []
        created = updated = validated = 0
        now = utcnow()
        for (dimension, pattern_key, fingerprint), slot in tally.items():
            card = slot["card"]
            count = int(slot["count"])
            existing = session.scalar(
                select(NarrativeExperience).where(
                    NarrativeExperience.dimension == dimension,
                    NarrativeExperience.pattern_key == pattern_key,
                    NarrativeExperience.constraint_fingerprint == fingerprint,
                )
            )
            target_occurrences = max(
                int(existing.occurrences or 0) if existing is not None else 0,
                count,
            )
            from_status = str(existing.status or "") if existing is not None else ""
            to_status = from_status
            if existing is None:
                to_status = "validated" if count >= threshold else "candidate"
            elif from_status == "candidate" and target_occurrences >= threshold:
                to_status = "validated"
            item = {
                "experience_id": existing.id if existing is not None else None,
                "dimension": dimension,
                "pattern_key": pattern_key,
                "source": existing.source if existing is not None else slot["source"],
                "feedback_count": count,
                "first_feedback_id": slot["first_feedback_id"],
                "from_occurrences": (
                    int(existing.occurrences or 0) if existing is not None else 0
                ),
                "to_occurrences": target_occurrences,
                "from_status": from_status,
                "to_status": to_status,
                "created": existing is None,
                "updated": existing is None
                or target_occurrences != int(existing.occurrences or 0)
                or to_status != from_status,
            }
            results.append(item)
            if dry_run:
                if item["created"]:
                    created += 1
                elif item["updated"]:
                    updated += 1
                if to_status == "validated" and from_status != "validated":
                    validated += 1
                continue
            if existing is not None:
                changed = item["updated"]
                existing.occurrences = target_occurrences
                if changed:
                    existing.updated_at = now
                if from_status == "candidate" and to_status == "validated":
                    history = list(existing.review_history_json or [])
                    history.append(
                        {
                            "from": "candidate",
                            "to": "validated",
                            "note": (
                                f"backfill validate: historical feedback count="
                                f"{count} >= {threshold}"
                            ),
                            "at": now.isoformat(),
                        }
                    )
                    existing.review_history_json = history
                    existing.status = "validated"
                    validated += 1
                if changed:
                    updated += 1
                item["experience_id"] = existing.id
                continue
            history = [
                {
                    "from": "",
                    "to": "candidate" if count < threshold else "validated",
                    "note": (
                        f"backfill from historical feedback: count={count} "
                        f"(first feedback#{slot['first_feedback_id']})"
                    ),
                    "at": now.isoformat(),
                }
            ]
            if count >= threshold:
                history.append(
                    {
                        "from": "candidate",
                        "to": "validated",
                        "note": f"backfill validate: count={count} >= {threshold}",
                        "at": now.isoformat(),
                    }
                )
            row = NarrativeExperience(
                evaluation_id=None,
                artifact_id=None,
                source=str(slot["source"])[:24],
                dimension=dimension,
                pattern_key=pattern_key,
                constraint_fingerprint=fingerprint,
                pattern=str(card.get("pattern") or ""),
                principle=str(card.get("principle") or ""),
                constraint_text=str(card.get("constraint_text") or ""),
                check_hint=str(card.get("check_hint") or ""),
                occurrences=count,
                status="validated" if count >= threshold else "candidate",
                review_history_json=history,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            session.flush()
            item["experience_id"] = row.id
            created += 1
            if row.status == "validated":
                validated += 1
        if not dry_run:
            session.flush()
    return {
        "schema_version": "feedback_experience_backfill.v1",
        "skipped": False,
        "dry_run": bool(dry_run),
        "scanned_feedback": len(rows),
        "matched_feedback": matched_feedback,
        "threshold": threshold,
        "cards": results,
        "created": created,
        "updated": updated,
        "validated": validated,
    }
