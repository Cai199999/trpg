"""冒险结束结算：冒险次数、硬核死亡、永久疯狂与特质过期。

只处理“房间已结束”的持久化结果，不做玩家存档/回退：
- 每完成一局，角色 `adventure_count + 1`，绑定角色，不挂档案；
- 硬核死亡：回滚属性到开局快照、保留特质、清空背包、角色进墓地；
- 永久疯狂：写入角色硬状态，普通恢复不可移除；
- 非硬核死亡：回滚到开局快照，不留下永久属性残留；
- `adventures:N` 特质在冒险结束递减，归零回滚其属性效果。
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.orm import Session

from app.application.trait_service import TraitService
from app.domain.traits import get_traits
from app.infrastructure.db.models import Character, CharacterRevision, Room, utcnow
from app.infrastructure.db.repository import GameRepository
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class AdventureSettlementService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()
        self.traits = TraitService(self.repo)

    def settle(self, session: Session, room: Room, ruleset: Any) -> dict[str, Any]:
        state = dict(room.state_json or {})
        if state.get("adventure_settled"):
            return dict(state.get("adventure_settlement") or {})

        lifecycle = dict(state.get("lifecycle") or {})
        status = str(lifecycle.get("status") or "")
        hardcore = room.difficulty == "hardcore"
        hardcore_death = hardcore and status == "dead"
        permanent_madness = status == "permanent_madness"
        characters: list[dict[str, Any]] = []
        expired: list[dict[str, Any]] = []

        for member in self.repo.list_members(session, room.id):
            room_character = self.repo.get_room_character_for_member(
                session, room.id, member.id
            )
            if room_character is None:
                continue
            profile_id = member.profile_id
            current_sheet = active_sheet(room_character)

            # 硬核死亡保留特质，不做 adventures:N 递减。
            if not hardcore_death:
                result = self.traits.expire_after_adventure(
                    session, room, room_character, ruleset, profile_id=profile_id
                )
                expired.extend(result.get("expired") or [])
                current_sheet = active_sheet(room_character)

            character = (
                session.get(Character, room_character.character_id)
                if room_character.character_id
                else None
            )
            if character is None:
                characters.append(
                    {
                        "profile_id": profile_id,
                        "character_id": None,
                        "status": status or "alive",
                        "adventure_count": None,
                    }
                )
                continue

            character.adventure_count = int(character.adventure_count or 0) + 1
            character.updated_at = utcnow()
            if hardcore_death:
                self._apply_hardcore_death(
                    session,
                    room,
                    room_character,
                    character,
                    current_sheet,
                )
            elif permanent_madness:
                self._apply_permanent_madness(
                    session, room, room_character, character, current_sheet
                )
            elif status == "dead":
                # 非硬核死亡：回滚到开局快照，不写永久属性残留。
                snapshot = copy.deepcopy(room_character.snapshot_json or current_sheet)
                snapshot["traits"] = get_traits(current_sheet)
                snapshot["lifecycle_status"] = "dead"
                snapshot["adventure_count"] = character.adventure_count
                room_character.state_json = snapshot
                self._append_revision(
                    session, character, snapshot, "non_hardcore_death_rollback"
                )
            else:
                # 正常结束：累计次数并让房间状态带上最新 traits/次数；
                # 具体角色卡仍由赛后保留流程写回。
                sheet = copy.deepcopy(character.sheet_json or {})
                sheet["adventure_count"] = character.adventure_count
                character.sheet_json = sheet
                room_sheet = active_sheet(room_character)
                room_sheet["adventure_count"] = character.adventure_count
                self.repo.update_character(session, room_character, room_sheet)

            characters.append(
                {
                    "profile_id": profile_id,
                    "character_id": character.id,
                    "status": character.status,
                    "adventure_count": character.adventure_count,
                }
            )

        summary = {
            "completed": True,
            "difficulty": room.difficulty,
            "lifecycle": status or "alive",
            "hardcore_death": hardcore_death,
            "permanent_madness": permanent_madness,
            "characters": characters,
            "expired_traits": expired,
        }
        state["adventure_settled"] = True
        state["adventure_settlement"] = summary
        self.repo.update_state(session, room, state)
        self.repo.append_event(
            session,
            room,
            "adventure.ended",
            "table",
            "table",
            "system",
            None,
            summary,
            canon=True,
        )
        return summary

    def _apply_hardcore_death(
        self,
        session: Session,
        room: Room,
        room_character: Any,
        character: Character,
        current_sheet: dict[str, Any],
    ) -> None:
        sheet = copy.deepcopy(room_character.snapshot_json or current_sheet)
        # 只保留特质，属性回滚到开局；背包清空，角色进墓地。
        sheet["traits"] = get_traits(current_sheet)
        sheet["inventory"] = []
        sheet["lifecycle_status"] = "dead"
        sheet["adventure_count"] = character.adventure_count
        character.sheet_json = sheet
        character.status = "dead"
        character.tags_json = sorted(set(character.tags_json or []) | {"dead"})
        character.origin = "retained"
        room_character.state_json = sheet
        self._append_revision(session, character, sheet, "hardcore_death")

    def _apply_permanent_madness(
        self,
        session: Session,
        room: Room,
        room_character: Any,
        character: Character,
        current_sheet: dict[str, Any],
    ) -> None:
        sheet = copy.deepcopy(current_sheet)
        sheet["traits"] = get_traits(current_sheet)
        sheet["lifecycle_status"] = "permanent_madness"
        sheet["adventure_count"] = character.adventure_count
        character.sheet_json = sheet
        character.status = "permanent_madness"
        character.updated_at = utcnow()
        room_character.state_json = sheet
        self._append_revision(session, character, sheet, "permanent_madness")

    def _append_revision(
        self,
        session: Session,
        character: Character,
        sheet: dict[str, Any],
        note: str,
    ) -> None:
        character.version = int(character.version or 1) + 1
        session.add(
            CharacterRevision(
                character_id=character.id,
                version=character.version,
                sheet_json=copy.deepcopy(sheet),
                ruleset_id=character.ruleset_id,
                ruleset_version=character.ruleset_version or "",
                schema_version=character.schema_version,
                change_note=note,
            )
        )
