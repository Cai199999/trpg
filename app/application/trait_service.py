"""特质生命周期：获取、叠加、移除与冒险结束过期。

硬口径：
- 永久且携带属性的特质只允许硬核房间；
- 同 trait_id 按 stacking 裁决，LLM 不参与；
- 特质携带的属性效果通过 EffectService 应用，移除时按账本整体回滚；
- 事件写 `trait.gained / trait.removed / trait.expired`。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.application.effect_service import EffectService, new_proposal_id
from app.domain.effects import EffectChange, EffectProposal
from app.domain.traits import (
    SCOPE_PERMANENT,
    expire_after_adventure as expire_traits_after_adventure,
    expire_for_event as expire_traits_for_event,
    find_trait,
    get_traits,
    merge_trait,
    normalize_trait,
    public_trait,
    set_traits,
)
from app.infrastructure.db.models import Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class TraitRejected(ValueError):
    """特质提议被引擎拒绝。"""


class TraitService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()
        self.effects = EffectService(self.repo)

    def grant(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        raw: dict[str, Any],
        ruleset: Any,
        *,
        profile_id: int | None = None,
        turn_id: str = "",
        source_type: str = "story_event",
        source_id: str = "",
    ) -> dict[str, Any]:
        incoming = normalize_trait(
            raw,
            source_type=source_type,
            source_id=source_id,
            turn_id=turn_id,
        )
        if (
            incoming["scope"] == SCOPE_PERMANENT
            and incoming["effects"]
            and room.difficulty != "hardcore"
        ):
            raise TraitRejected("永久且携带属性的特质只允许硬核房间")

        sheet = active_sheet(room_character)
        traits = get_traits(sheet)
        merged, action, affected = merge_trait(traits, incoming)
        if action == "ignored":
            return {
                "status": "ignored",
                "trait": public_trait(affected),
                "traits": [public_trait(item) for item in merged],
            }

        if action == "replaced":
            self._rollback(session, room, room_character, affected, ruleset)

        applied = self._apply_effects(
            session,
            room,
            room_character,
            incoming,
            ruleset,
            profile_id=profile_id,
            turn_id=turn_id,
            suffix=f"{action}:{int(affected.get('stacks') or 1)}",
        )
        if action == "stacked":
            affected = dict(affected)
            affected["applied_effects"] = (
                list(affected.get("applied_effects") or []) + applied
            )
            for index, item in enumerate(merged):
                if str(item.get("trait_id")) == str(affected.get("trait_id")):
                    merged[index] = affected
                    break
        elif action == "added":
            incoming["applied_effects"] = applied
            for index, item in enumerate(merged):
                if str(item.get("trait_id")) == str(incoming.get("trait_id")):
                    merged[index] = incoming
                    break
        else:
            incoming["applied_effects"] = applied
            for index, item in enumerate(merged):
                if str(item.get("trait_id")) == str(incoming.get("trait_id")):
                    merged[index] = incoming
                    break

        # EffectService 已经写入过新状态；必须重新读取，避免旧 sheet 覆盖回滚/生效值。
        sheet = active_sheet(room_character)
        set_traits(sheet, merged)
        self.repo.update_character(session, room_character, sheet)
        record = next(
            (
                item
                for item in merged
                if str(item.get("trait_id")) == str(incoming.get("trait_id"))
            ),
            incoming,
        )
        self.repo.append_event(
            session,
            room,
            "trait.gained",
            "table",
            self._visibility(record, profile_id),
            "system",
            None,
            {
                "trait": public_trait(record),
                "action": action,
                "applied": applied,
                "turn_id": turn_id,
            },
        )
        return {
            "status": action,
            "trait": public_trait(record),
            "applied": applied,
            "traits": [public_trait(item) for item in merged],
        }

    def remove(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        trait_id: str,
        ruleset: Any,
        *,
        profile_id: int | None = None,
        turn_id: str = "",
        reason: str = "",
    ) -> dict[str, Any]:
        sheet = active_sheet(room_character)
        traits = get_traits(sheet)
        trait = find_trait(sheet, trait_id)
        if trait is None:
            raise TraitRejected(f"角色没有特质：{trait_id}")
        rolled_back = self._rollback(
            session, room, room_character, trait, ruleset, suffix="remove"
        )
        kept = [
            dict(item) for item in traits if str(item.get("trait_id")) != str(trait_id)
        ]
        sheet = active_sheet(room_character)
        set_traits(sheet, kept)
        self.repo.update_character(session, room_character, sheet)
        self.repo.append_event(
            session,
            room,
            "trait.removed",
            "table",
            self._visibility(trait, profile_id),
            "system",
            None,
            {
                "trait": public_trait(trait),
                "rolled_back": rolled_back,
                "reason": reason,
                "turn_id": turn_id,
            },
        )
        return {
            "status": "removed",
            "trait": public_trait(trait),
            "rolled_back": rolled_back,
            "traits": [public_trait(item) for item in kept],
        }

    def expire_for_event(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        event_id: str,
        ruleset: Any,
        *,
        profile_id: int | None = None,
        turn_id: str = "",
    ) -> list[dict[str, Any]]:
        sheet = active_sheet(room_character)
        kept, removed = expire_traits_for_event(get_traits(sheet), event_id)
        if not removed:
            return []
        for trait in removed:
            self._rollback(
                session, room, room_character, trait, ruleset, suffix="event"
            )
        sheet = active_sheet(room_character)
        set_traits(sheet, kept)
        self.repo.update_character(session, room_character, sheet)
        for trait in removed:
            self.repo.append_event(
                session,
                room,
                "trait.expired",
                "table",
                self._visibility(trait, profile_id),
                "system",
                None,
                {
                    "trait": public_trait(trait),
                    "reason": f"event:{event_id}",
                    "turn_id": turn_id,
                },
            )
        return [public_trait(item) for item in removed]

    def expire_after_adventure(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        ruleset: Any,
        *,
        profile_id: int | None = None,
    ) -> dict[str, Any]:
        sheet = active_sheet(room_character)
        kept, removed = expire_traits_after_adventure(get_traits(sheet))
        for trait in removed:
            self._rollback(
                session, room, room_character, trait, ruleset, suffix="adventure"
            )
        sheet = active_sheet(room_character)
        set_traits(sheet, kept)
        self.repo.update_character(session, room_character, sheet)
        for trait in removed:
            self.repo.append_event(
                session,
                room,
                "trait.expired",
                "table",
                self._visibility(trait, profile_id),
                "system",
                None,
                {
                    "trait": public_trait(trait),
                    "reason": "adventure_end",
                },
            )
        return {
            "kept": [public_trait(item) for item in kept],
            "expired": [public_trait(item) for item in removed],
        }

    def _apply_effects(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        trait: dict[str, Any],
        ruleset: Any,
        *,
        profile_id: int | None,
        turn_id: str,
        suffix: str,
    ) -> list[dict[str, Any]]:
        effects = [
            item for item in trait.get("effects") or [] if isinstance(item, dict)
        ]
        if not effects:
            return []
        changes = tuple(
            EffectChange(
                path=str(item.get("path") or ""),
                op=str(item.get("op") or "add"),
                value=int(item["value"]) if item.get("value") is not None else None,
                value_expr=(
                    str(item["value_expr"]) if item.get("value_expr") else None
                ),
                reason=str(item.get("reason") or f"trait:{trait['trait_id']}"),
                scope="adventure",
            )
            for item in effects
        )
        proposal = EffectProposal(
            proposal_id=new_proposal_id(),
            changes=changes,
            source_type="trait",
            source_id=str(trait.get("trait_id") or ""),
            target_type="character",
            target_id=str(profile_id or ""),
            turn_id=turn_id,
            # 每次获取/叠加都是新的结算；同一特质移除后再次获取必须重新生效。
            idempotency_key=(
                f"trait:{room.id}:{room_character.id}:"
                f"{trait.get('trait_id')}:{suffix}:{new_proposal_id()}"
            ),
        )
        result = self.effects.propose_and_apply(
            session, room, room_character, proposal, ruleset
        )
        verdict = result.get("verdict") or {}
        if verdict.get("status") != "accepted":
            reasons = [
                str(item.get("reason") or "")
                for item in result.get("rejected") or []
                if isinstance(item, dict)
            ]
            raise TraitRejected(
                "特质效果被拒绝：" + ("；".join(reasons) or "规则集拒绝")
            )
        return list(result.get("applied") or [])

    def _rollback(
        self,
        session: Session,
        room: Room,
        room_character: RoomCharacter,
        trait: dict[str, Any],
        ruleset: Any,
        *,
        suffix: str = "rollback",
    ) -> list[dict[str, Any]]:
        records = [
            item
            for item in trait.get("applied_effects") or []
            if isinstance(item, dict)
        ]
        if not records:
            return []
        changes: list[EffectChange] = []
        for record in records:
            field = str(record.get("field") or "")
            if not field:
                continue
            before = int(record.get("before") or 0)
            after = int(record.get("after") or 0)
            if str(record.get("op") or "add") == "set":
                changes.append(
                    EffectChange(
                        path=field,
                        op="set",
                        value=before,
                        reason=f"remove_trait:{trait.get('trait_id')}",
                    )
                )
            else:
                delta = before - after
                if delta:
                    changes.append(
                        EffectChange(
                            path=field,
                            op="add",
                            value=delta,
                            reason=f"remove_trait:{trait.get('trait_id')}",
                        )
                    )
        if not changes:
            return []
        proposal = EffectProposal(
            proposal_id=new_proposal_id(),
            changes=tuple(changes),
            source_type="trait_remove",
            source_id=str(trait.get("trait_id") or ""),
            target_type="character",
            target_id=str(room_character.member_id),
            idempotency_key=(
                f"trait_remove:{room.id}:{room_character.id}:"
                f"{trait.get('trait_id')}:{suffix}:{new_proposal_id()}"
            ),
        )
        result = self.effects.propose_and_apply(
            session, room, room_character, proposal, ruleset
        )
        verdict = result.get("verdict") or {}
        if verdict.get("status") != "accepted":
            raise TraitRejected("特质回滚被规则集拒绝")
        return list(result.get("applied") or [])

    @staticmethod
    def _visibility(trait: dict[str, Any], profile_id: int | None) -> str:
        if str(trait.get("visibility") or "owner") == "table":
            return "table"
        return f"player:{profile_id}" if profile_id else "dm"
