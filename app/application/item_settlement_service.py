"""局内道具结算：房间结束时回滚道具效果并清理道具。

边界：
- 只处理本房间的 active 道具；
- 只回滚 `effect.applied` 中 `source_type=item_use` 的效果；
- 已回滚过的原始事件不重复回滚；
- 道具改为 expired，保留审计记录，不物理删除。
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.orm import Session

from app.domain.rulesets.models import Effect
from app.infrastructure.db.models import Room
from app.infrastructure.db.repository import GameRepository
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class ItemSettlementService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def settle(self, session: Session, room: Room, ruleset: Any) -> dict[str, Any]:
        items = self.repo.list_items(
            session, room.id, status="active", include_public=False
        )
        items += self.repo.list_items(
            session, room.id, status="consumed", include_public=False
        )
        events = self.repo.list_events(session, room.id)
        rolled_sequences = {
            int((event.get("payload") or {}).get("original_seq") or 0)
            for event in events
            if event["type"] == "effect.rolled_back"
        }

        rollbacks: list[dict[str, Any]] = []
        for event in events:
            if event["type"] != "effect.applied":
                continue
            payload = event.get("payload") or {}
            if payload.get("source_type") != "item_use":
                continue
            if int(payload.get("original_seq") or 0) in rolled_sequences:
                continue
            if event["seq"] in rolled_sequences:
                continue
            delta = int(payload.get("before") or 0) - int(payload.get("after") or 0)
            if delta == 0:
                continue
            profile_id = payload.get("target_id")
            if not profile_id:
                continue
            rollbacks.append(
                {
                    "profile_id": str(profile_id),
                    "field": str(payload.get("field") or ""),
                    "delta": delta,
                    "original_seq": event["seq"],
                    "source_id": str(payload.get("source_id") or ""),
                }
            )

        rolled_back = 0
        failed = 0
        for rollback in rollbacks:
            member = self.repo.get_member_by_profile(
                session, room.id, int(rollback["profile_id"])
            )
            room_character = (
                self.repo.get_room_character_for_member(session, room.id, member.id)
                if member
                else None
            )
            if room_character is None:
                failed += 1
                continue
            result = ruleset.apply_effects(
                active_sheet(room_character),
                [
                    Effect(
                        kind="delta",
                        target=rollback["field"],
                        value=rollback["delta"],
                    )
                ],
            )
            if result.rejected or not result.applied:
                failed += 1
                continue
            self.repo.update_character(session, room_character, result.actor)
            effect = result.applied[0]
            self.repo.append_event(
                session,
                room,
                "effect.rolled_back",
                "system",
                "dm",
                "system",
                None,
                {
                    "original_seq": rollback["original_seq"],
                    "source_id": rollback["source_id"],
                    "field": rollback["field"],
                    "delta": rollback["delta"],
                    "before": effect.meta.get("before"),
                    "after": effect.meta.get("after"),
                    "reason": "item_settlement",
                },
                canon=True,
            )
            self.repo.append_event(
                session,
                room,
                "state.changed",
                "table",
                "table",
                "system",
                None,
                {
                    "field": rollback["field"],
                    "before": effect.meta.get("before"),
                    "after": effect.meta.get("after"),
                    "reason": "item_rollback",
                },
                canon=True,
            )
            rolled_back += 1

        for item in items:
            # 仓库来源道具：未消耗则原样归还，已消耗则从仓库删除。
            if item.source_type == "warehouse" and item.source_id:
                warehouse_item = self.repo.get_warehouse_item(
                    session,
                    int(item.source_id),
                    profile_id=item.owner_profile_id,
                )
                if warehouse_item is not None:
                    if item.status == "consumed":
                        self.repo.update_warehouse_item(
                            session, warehouse_item, status="deleted"
                        )
                        event_type = "warehouse.consumed"
                    else:
                        self.repo.update_warehouse_item(
                            session,
                            warehouse_item,
                            status="active",
                            uses_remaining=item.uses_remaining,
                            effects_json=copy.deepcopy(item.effects_json or []),
                        )
                        event_type = "warehouse.returned"
                    self.repo.append_event(
                        session,
                        room,
                        event_type,
                        "table",
                        f"player:{item.owner_profile_id}",
                        "system",
                        None,
                        {
                            "warehouse_item_id": warehouse_item.id,
                            "room_item_id": item.id,
                            "uses_remaining": item.uses_remaining,
                        },
                        canon=True,
                    )
            self.repo.update_item(session, item, status="expired")
            if item.container == "public":
                visibility = "table"
            elif item.owner_profile_id:
                visibility = f"player:{item.owner_profile_id}"
            elif getattr(item, "owner_member_id", None):
                visibility = f"member:{item.owner_member_id}"
            else:
                visibility = "personal"
            self.repo.append_event(
                session,
                room,
                "item.expired",
                "table",
                visibility,
                "system",
                None,
                {
                    "item_id": item.id,
                    "item_name": item.name,
                    "container": item.container,
                    "owner_profile_id": item.owner_profile_id,
                    "owner_member_id": getattr(item, "owner_member_id", None),
                    "reason": "room_ended",
                },
                canon=True,
            )

        if items or rolled_back or failed:
            self.repo.append_event(
                session,
                room,
                "adventure.rollback_triggered",
                "system",
                "dm",
                "system",
                None,
                {
                    "reason": "room_ended",
                    "item_count": len(items),
                    "rolled_back": rolled_back,
                    "failed": failed,
                    "item_ids": [item.id for item in items],
                },
                canon=True,
            )

        session_reset = self._reset_session_fields(session, room, ruleset)

        return {
            "items": len(items),
            "rolled_back": rolled_back,
            "failed": failed,
            "session_reset": session_reset,
        }

    def _reset_session_fields(
        self, session: Session, room: Room, ruleset: Any = None
    ) -> dict[str, Any]:
        """按模组配置回退仅限当局的资源字段。

        数据来自 run_sheet.session_reset_fields；只回退到房间开局快照值，
        不影响永久疯狂/死亡等生命周期判定。
        """
        run_sheet = room.run_sheet_json or {}
        reset_fields = [
            str(item).strip()
            for item in (run_sheet.get("session_reset_fields") or [])
            if str(item).strip()
        ]
        if not reset_fields:
            return {}
        state = dict(room.state_json or {})
        if state.get("session_reset_fields_applied"):
            return dict(state.get("session_reset_fields_applied") or {})
        from app.domain.rulesets.spi import narration_validation_spec_for

        spec = narration_validation_spec_for(ruleset)

        def resource_for(field_name: str) -> Any | None:
            key = str(field_name or "").strip().lower()
            return next(
                (
                    item
                    for item in spec.resources
                    if item.key.lower() == key
                    or any(str(alias).lower() == key for alias in item.aliases)
                ),
                None,
            )

        def path_value(source: dict[str, Any], path: tuple[str, ...]) -> Any | None:
            current_value: Any = source
            for part in path:
                if isinstance(current_value, dict) and part in current_value:
                    current_value = current_value[part]
                else:
                    return None
            return current_value

        def set_path_value(
            target: dict[str, Any], path: tuple[str, ...], value: Any
        ) -> None:
            current_value = target
            for part in path[:-1]:
                next_value = current_value.get(part)
                if not isinstance(next_value, dict):
                    next_value = {}
                    current_value[part] = next_value
                current_value = next_value
            current_value[path[-1]] = value

        results: list[dict[str, Any]] = []
        for member in self.repo.list_members(session, room.id):
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            if room_character is None:
                continue
            snapshot = copy.deepcopy(room_character.snapshot_json or {})
            current = copy.deepcopy(active_sheet(room_character))
            changes: dict[str, dict[str, Any]] = {}
            for field in reset_fields:
                resource = resource_for(field)
                if resource is None:
                    continue
                initial = None
                for path in resource.paths:
                    candidate = path_value(snapshot, path)
                    if candidate is not None:
                        initial = candidate
                        break
                if initial is None:
                    continue
                before = None
                for path in resource.paths:
                    candidate = path_value(current, path)
                    if candidate is not None:
                        before = candidate
                        break
                if int(before or 0) != int(initial):
                    changes[field] = {
                        "before": int(before or 0),
                        "after": int(initial),
                    }
                for path in resource.paths:
                    set_path_value(current, path, int(initial))
            if not changes:
                continue
            self.repo.update_character(session, room_character, current)
            name = str(current.get("name") or "角色")
            payload = {
                "character_id": room_character.character_id,
                "member_id": member.id,
                "name": name,
                "fields": changes,
                "reason": "session_only_fields",
            }
            results.append(payload)
            self.repo.append_event(
                session,
                room,
                "character.session_reset",
                "table",
                f"player:{member.profile_id}" if member.profile_id else "dm",
                "system",
                None,
                payload,
                canon=True,
            )
        summary = {"fields": reset_fields, "characters": results}
        state["session_reset_fields_applied"] = summary
        self.repo.update_state(session, room, state)
        return summary
