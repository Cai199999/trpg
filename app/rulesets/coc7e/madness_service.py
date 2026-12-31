"""CoC 疯狂运行时：短暂疯狂按世界时钟到期，长期疯狂由治疗工具恢复。

- 数据与规则来自 `app/domain/coc_madness.py`；
- 这里只负责读取角色卡/世界时钟、写回状态与事件，不依赖具体模组文案。
"""

from __future__ import annotations
from app.domain.ruleset_profiles import supports_capability

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.coc_madness import bout_expired
from app.infrastructure.db.models import Room, RoomCharacter
from app.infrastructure.db.repository import GameRepository
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class MadnessService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    @staticmethod
    def current_world_clock(state: dict[str, Any] | None) -> int:
        state = state or {}
        return max(
            int(state.get("world_clock_min", 0) or 0),
            int(state.get("clock_min", 0) or 0),
        )

    def expire_for_room(
        self,
        session: Session,
        room: Room,
        state: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """移除已到期的短暂疯狂；返回发生的事件，并同步 state flags。"""
        if not supports_capability(room.ruleset_id, "sanity_madness"):
            return []
        clock = self.current_world_clock(state)
        if clock <= 0:
            return []
        rows = list(
            session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all()
        )
        expired: list[dict[str, Any]] = []
        for row in rows:
            sheet = active_sheet(row)
            madness = dict(sheet.get("madness") or {})
            temporary = madness.get("temporary")
            if not isinstance(temporary, dict) or not bout_expired(temporary, clock):
                continue
            bout_id = str(temporary.get("id") or "")
            name = str(temporary.get("name") or "")
            label = f"临时疯狂（{name}）"
            conditions = [
                str(item)
                for item in (sheet.get("conditions") or [])
                if str(item) != label and not str(item).startswith("临时疯狂")
            ]
            sheet["conditions"] = conditions
            if isinstance(sheet.get("combat"), dict):
                sheet["combat"]["conditions"] = list(conditions)
            madness.pop("temporary", None)
            history = list(madness.get("history") or [])
            history.append(
                {
                    "kind": "temporary",
                    "id": bout_id,
                    "name": name,
                    "recovered_world_clock_min": clock,
                }
            )
            madness["history"] = history[-20:]
            sheet["madness"] = madness
            self.repo.update_character(session, row, sheet)
            payload = {
                "character_id": row.id,
                "character_name": str(sheet.get("name") or ""),
                "bout": {
                    "id": bout_id,
                    "name": name,
                    "duration_min": temporary.get("duration_min"),
                    "started_world_clock_min": temporary.get(
                        "started_world_clock_min"
                    ),
                    "expires_world_clock_min": temporary.get(
                        "expires_world_clock_min"
                    ),
                },
                "condition": label,
                "recovered_world_clock_min": clock,
            }
            self.repo.append_event(
                session,
                room,
                "sanity.bout_ended",
                "table",
                "table",
                "system",
                None,
                payload,
            )
            expired.append(payload)
        self.sync_state_flags(session, room, state)
        return expired

    def sync_state_flags(
        self,
        session: Session,
        room: Room,
        state: dict[str, Any],
    ) -> bool:
        """按角色卡实际疯狂状态修正房间 flags，避免残留旧标记。"""
        if not supports_capability(room.ruleset_id, "sanity_madness"):
            return False
        rows = list(
            session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all()
        )
        has_temporary = False
        has_indefinite = False
        active_bout_flags: set[str] = set()
        for row in rows:
            sheet = active_sheet(row)
            madness = sheet.get("madness") or {}
            temporary = madness.get("temporary")
            if isinstance(temporary, dict):
                has_temporary = True
                bout_id = str(temporary.get("id") or "")
                if bout_id:
                    active_bout_flags.add(f"bout:{bout_id}")
            if isinstance(madness.get("indefinite"), dict):
                has_indefinite = True
        flags = list(state.get("flags") or [])
        kept: list[Any] = []
        for flag in flags:
            text = str(flag)
            if text == "temporary_insanity" and not has_temporary:
                continue
            if text == "indefinite_insanity" and not has_indefinite:
                continue
            if text.startswith("bout:") and text not in active_bout_flags:
                continue
            kept.append(flag)
        if kept == flags:
            return False
        state["flags"] = kept
        return True
