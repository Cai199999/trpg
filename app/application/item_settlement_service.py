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
from app.rulesets.custom_d100.common import active_sheet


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
            visibility = (
                "table"
                if item.container == "public"
                else f"player:{item.owner_profile_id}"
            )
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

        return {
            "items": len(items),
            "rolled_back": rolled_back,
            "failed": failed,
        }
