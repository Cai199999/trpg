"""效果裁决服务：LLM/引擎提议 → 规则引擎裁决 → 写状态与账本。

边界：
- 只通过 RuleSet.apply_effects 改角色属性；
- 每次变更写 effect.proposed / effect.applied / effect.rejected；
- 同时保留 state.changed，兼容现有前端与诊断；
- 使用前只展示定义形式，结算后才写具体数值。
"""

from __future__ import annotations

import secrets
from typing import Any, Sequence

from sqlalchemy.orm import Session

from app.config import settings
from app.domain.effects import (
    EffectChange,
    EffectProposal,
    EffectVerdict,
    display_after,
)
from app.domain.rulesets.dice import DiceRng
from app.domain.rulesets.models import Effect
from app.domain.rulesets.base import RuleSet
from app.infrastructure.db.models import Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.domain.rulesets.spi import active_sheet_for as active_sheet


def _field_for_path(path: str) -> str:
    """把 path 收敛到规则引擎认识的字段名。

    `derived.<field>` → `<field>`；
    不在白名单内的字段交给规则集拒绝，不在这里猜测。
    """
    value = str(path or "").strip()
    if value.startswith("derived."):
        return value.split(".", 1)[1]
    return value


def _signed(value: int) -> str:
    return f"+{value}" if value >= 0 else str(value)


class EffectService:
    def __init__(self, repo: GameRepository) -> None:
        self.repo = repo

    def propose_and_apply(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        proposal: EffectProposal,
        ruleset: RuleSet,
    ) -> dict[str, Any]:
        """裁决一条提议；接受则写状态，拒绝则只写事件。"""
        existing = self._find_idempotent(session, room, proposal.idempotency_key)
        if existing is not None:
            return existing

        proposal_payload = proposal.to_payload()
        self._append(
            session,
            room,
            "effect.proposed",
            proposal_payload,
            channel="system",
            visibility="dm",
            author_type="ai",
        )

        if not proposal.changes:
            return self._reject(
                session, room, proposal, [], "empty_changes", proposal_payload
            )

        resolved: list[tuple[EffectChange, str, int, list[int], int]] = []
        rejected: list[dict[str, Any]] = []
        for change in proposal.changes:
            if change.op not in {"add", "set"}:
                rejected.append(
                    {
                        "path": change.path,
                        "op": change.op,
                        "reason": "当前只支持 add / set",
                    }
                )
                continue
            field_name = _field_for_path(change.path)
            if not field_name:
                rejected.append({"path": change.path, "reason": "空 path"})
                continue
            if change.value_expr:
                try:
                    roll = DiceRng(settings.dice_seed).roll(change.value_expr)
                except ValueError as exc:
                    rejected.append(
                        {
                            "path": change.path,
                            "value_expr": change.value_expr,
                            "reason": f"非法骰子表达式：{exc}",
                        }
                    )
                    continue
                resolved.append(
                    (change, field_name, roll.total, list(roll.rolls), roll.total)
                )
                continue
            if change.value is None:
                rejected.append(
                    {"path": change.path, "reason": "缺少 value 或 value_expr"}
                )
                continue
            value = int(change.value)
            resolved.append((change, field_name, value, [], value))

        if rejected:
            return self._reject(
                session, room, proposal, rejected, "invalid_changes", proposal_payload
            )

        effects = [
            Effect(
                kind="delta" if change.op == "add" else "set",
                target=field_name,
                value=value,
            )
            for change, field_name, value, _rolls, _total in resolved
        ]
        try:
            result = ruleset.apply_effects(active_sheet(room_character), effects)
        except Exception as exc:  # 规则集异常也要落拒绝事件，避免静默失败
            return self._reject(
                session,
                room,
                proposal,
                [{"reason": f"规则集异常：{exc}"}],
                "ruleset_error",
                proposal_payload,
            )
        if result.rejected or len(result.applied) != len(resolved):
            rejected = [dict(item) for item in result.rejected] or [
                {"reason": "规则集拒绝或只应用了部分效果"}
            ]
            return self._reject(
                session, room, proposal, rejected, "ruleset_rejected", proposal_payload
            )

        self.repo.update_character(session, room_character, result.actor)

        applied: list[dict[str, Any]] = []
        for (change, field_name, _value, rolls, total), effect in zip(
            resolved, result.applied
        ):
            before = int(effect.meta.get("before", 0))
            after = int(effect.meta.get("after", 0))
            payload = {
                "proposal_id": proposal.proposal_id,
                "source_type": proposal.source_type,
                "source_id": proposal.source_id,
                "target_type": proposal.target_type,
                "target_id": proposal.target_id,
                "turn_id": proposal.turn_id,
                "field": field_name,
                "op": change.op,
                "value_expr": change.value_expr,
                "rolls": rolls,
                "total": total,
                "before": before,
                "after": after,
                "display_before": change.display(),
                "display_after": display_after(
                    field_name,
                    before,
                    after,
                    rolls=rolls if change.value_expr else None,
                    total=total if change.value_expr else None,
                ),
                "reason": change.reason or "proposal",
                "idempotency_key": proposal.idempotency_key,
            }
            self._append(
                session,
                room,
                "effect.applied",
                payload,
                channel="table",
                visibility="table",
                author_type="ai",
                canon=True,
            )
            self._append(
                session,
                room,
                "state.changed",
                {
                    "field": field_name,
                    "before": before,
                    "after": after,
                    "reason": change.reason or "proposal",
                },
                channel="table",
                visibility="table",
                author_type="ai",
                canon=True,
            )
            applied.append(payload)

        verdict = EffectVerdict(
            proposal_id=proposal.proposal_id,
            status="accepted",
            applied=tuple(applied),
        )
        return {
            "proposal": proposal_payload,
            "verdict": verdict.to_payload(),
            "applied": applied,
            "rejected": [],
        }

    def record_applied(
        self,
        session: Session,
        room: Room,
        applied: Sequence[Effect],
        *,
        source_type: str,
        source_id: str = "",
        reason: str = "",
        proposal_id: str = "",
        idempotency_key: str = "",
    ) -> list[dict[str, Any]]:
        """记录已经由规则集应用的效果（如检定自带的资源变化）。"""
        payloads: list[dict[str, Any]] = []
        for effect in applied:
            field_name = effect.target
            before = int(effect.meta.get("before", 0))
            after = int(effect.meta.get("after", 0))
            delta = after - before
            payload = {
                "proposal_id": proposal_id,
                "source_type": source_type,
                "source_id": source_id,
                "field": field_name,
                "op": "add",
                "value_expr": None,
                "rolls": [],
                "total": delta,
                "before": before,
                "after": after,
                "display_before": _signed(delta),
                "display_after": display_after(field_name, before, after),
                "reason": reason,
                "idempotency_key": idempotency_key,
            }
            self._append(
                session,
                room,
                "effect.applied",
                payload,
                channel="table",
                visibility="table",
                author_type="system",
                canon=True,
            )
            self._append(
                session,
                room,
                "state.changed",
                {
                    "field": field_name,
                    "before": before,
                    "after": after,
                    "reason": reason,
                },
                channel="table",
                visibility="table",
                author_type="system",
                canon=True,
            )
            payloads.append(payload)
        return payloads

    def _reject(
        self,
        session: Session,
        room: Room,
        proposal: EffectProposal,
        rejected: list[dict[str, Any]],
        reason: str,
        proposal_payload: dict[str, Any],
    ) -> dict[str, Any]:
        event = self._append(
            session,
            room,
            "effect.rejected",
            {
                **proposal_payload,
                "reason": reason,
                "rejected": rejected,
            },
            channel="system",
            visibility="dm",
            author_type="ai",
        )
        verdict = EffectVerdict(
            proposal_id=proposal.proposal_id,
            status="rejected",
            rejected=tuple(rejected),
            reason=reason,
            event_ids=(event.seq,),
        )
        return {
            "proposal": proposal_payload,
            "verdict": verdict.to_payload(),
            "applied": [],
            "rejected": rejected,
        }

    def _find_idempotent(
        self, session: Session, room: Room, key: str
    ) -> dict[str, Any] | None:
        if not key:
            return None
        for event in reversed(self.repo.list_events(session, room.id)):
            if event["type"] not in {"effect.applied", "effect.rejected"}:
                continue
            payload = event.get("payload") or {}
            if payload.get("idempotency_key") != key:
                continue
            status = "accepted" if event["type"] == "effect.applied" else "rejected"
            return {
                "proposal": payload.get("proposal") or {},
                "verdict": {"status": status, "idempotent": True},
                "applied": [payload] if status == "accepted" else [],
                "rejected": [] if status == "accepted" else [payload],
            }
        return None

    def _append(
        self,
        session: Session,
        room: Room,
        event_type: str,
        payload: dict[str, Any],
        *,
        channel: str,
        visibility: str,
        author_type: str,
        canon: bool = False,
    ):
        return self.repo.append_event(
            session,
            room,
            event_type,
            channel,
            visibility,
            author_type,
            None,
            payload,
            canon=canon,
        )


def new_proposal_id() -> str:
    return secrets.token_hex(8)
