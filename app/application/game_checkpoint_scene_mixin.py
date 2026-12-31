"""GameService 切片：检查点与分头场景。

从 game_service.py 抽离的检查点创建/恢复与多人分头/汇合场景方法，
通过 Mixin 复用原服务依赖与事务边界。
"""

from __future__ import annotations

import copy
import secrets
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.domain.errors import GameError
from app.domain.views import SessionView
from app.infrastructure.db.models import (
    Event,
    ItemInstance,
    Room,
    RoomCharacter,
    utcnow,
)
from app.infrastructure.db.session import db_session
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class GameCheckpointSceneMixin:
    def _room_checkpoint_snapshot(self, session: Session, room: Room) -> dict[str, Any]:
        scene = self.repo.get_scene(session, room.id)
        characters = []
        for row in session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all():
            characters.append(
                {
                    "id": row.id,
                    "member_id": row.member_id,
                    "character_id": row.character_id,
                    "snapshot_json": copy.deepcopy(row.snapshot_json or {}),
                    "state_json": copy.deepcopy(row.state_json or {}),
                    "approval_status": row.approval_status,
                }
            )
        items = []
        for item in session.scalars(
            select(ItemInstance).where(ItemInstance.room_id == room.id)
        ).all():
            items.append(
                {
                    "id": item.id,
                    "owner_profile_id": item.owner_profile_id,
                    "owner_member_id": getattr(item, "owner_member_id", None),
                    "container": item.container,
                    "item_type": item.item_type,
                    "name": item.name,
                    "description": item.description,
                    "uses_remaining": item.uses_remaining,
                    "effects_json": copy.deepcopy(item.effects_json or []),
                    "visibility": item.visibility,
                    "node_id": item.node_id,
                    "clue_id": item.clue_id,
                    "source_type": item.source_type,
                    "source_id": item.source_id,
                    "status": item.status,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                    "updated_at": item.updated_at.isoformat() if item.updated_at else None,
                }
            )
        return {
            "title": room.title,
            "status": room.status,
            "difficulty": room.difficulty,
            "visibility": room.visibility,
            "allow_late_join": room.allow_late_join,
            "allow_custom_character": room.allow_custom_character,
            "time_target_min": room.time_target_min,
            "started_at": room.started_at.isoformat() if room.started_at else None,
            "ended_at": room.ended_at.isoformat() if room.ended_at else None,
            "state_json": copy.deepcopy(room.state_json or {}),
            "run_sheet_json": copy.deepcopy(room.run_sheet_json or {}),
            "scene_json": copy.deepcopy((scene.scene_json if scene else {}) or {}),
            "characters": characters,
            "items": items,
        }

    def create_checkpoint(
        self, session_id: int, profile_id: int, label: str = ""
    ) -> dict[str, Any]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            if room.status not in {"playing", "paused", "ended"}:
                raise GameError("ROOM_STATE_INVALID", "当前状态不能保存检查点", 409)
            snapshot = self._room_checkpoint_snapshot(session, room)
            checkpoint_id = secrets.token_hex(6)
            payload = {
                "checkpoint_id": checkpoint_id,
                "label": str(label or "").strip()[:80],
                "created_at": utcnow().isoformat(),
                "turn_count": int((room.state_json or {}).get("turn_count", 0) or 0),
                "snapshot": snapshot,
            }
            event = self.repo.append_event(
                session,
                room,
                "room.checkpoint",
                "dm",
                "dm",
                "system",
                None,
                payload,
                canon=True,
            )
            return {
                "checkpoint_id": checkpoint_id,
                "label": payload["label"],
                "seq": event.seq,
                "created_at": payload["created_at"],
                "turn_count": payload["turn_count"],
            }

    def list_checkpoints(self, session_id: int, profile_id: int) -> list[dict[str, Any]]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            if self.repo.get_member_by_profile(session, room.id, profile_id) is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            events = session.scalars(
                select(Event)
                .where(Event.room_id == room.id, Event.type == "room.checkpoint")
                .order_by(Event.seq)
            ).all()
            return [
                {
                    "checkpoint_id": str((event.payload_json or {}).get("checkpoint_id") or ""),
                    "label": str((event.payload_json or {}).get("label") or ""),
                    "seq": event.seq,
                    "created_at": str((event.payload_json or {}).get("created_at") or ""),
                    "turn_count": int((event.payload_json or {}).get("turn_count") or 0),
                }
                for event in events
            ]

    def restore_checkpoint(
        self, session_id: int, profile_id: int, checkpoint_id: str
    ) -> SessionView:
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            candidates = session.scalars(
                select(Event)
                .where(Event.room_id == room.id, Event.type == "room.checkpoint")
                .order_by(Event.seq.desc())
            ).all()
            target = next(
                (
                    item
                    for item in candidates
                    if str((item.payload_json or {}).get("checkpoint_id") or "")
                    == checkpoint_id
                ),
                None,
            )
            if target is None:
                raise GameError("CHECKPOINT_NOT_FOUND", "检查点不存在", 404)
            snapshot = (target.payload_json or {}).get("snapshot") or {}
            if not isinstance(snapshot, dict):
                raise GameError("CHECKPOINT_INVALID", "检查点数据不完整", 409)
            for field in (
                "title",
                "status",
                "difficulty",
                "visibility",
                "allow_late_join",
                "allow_custom_character",
                "time_target_min",
            ):
                if field in snapshot:
                    setattr(room, field, snapshot[field])
            from datetime import datetime
            for field in ("started_at", "ended_at"):
                raw = snapshot.get(field)
                if raw:
                    try:
                        setattr(room, field, datetime.fromisoformat(str(raw)))
                    except ValueError:
                        pass
                else:
                    setattr(room, field, None)
            self.repo.update_run_sheet(
                session,
                room,
                snapshot.get("run_sheet_json") or {},
            )
            self.repo.update_state(
                session,
                room,
                snapshot.get("state_json") or {},
            )
            room.updated_at = utcnow()
            scene = self.repo.get_scene(session, room.id)
            scene_json = copy.deepcopy(snapshot.get("scene_json") or {})
            if scene is not None and scene_json:
                self.repo.update_scene(session, scene, scene_json)
            for row in snapshot.get("characters") or []:
                if not isinstance(row, dict):
                    continue
                room_character = session.get(RoomCharacter, int(row.get("id") or 0))
                if room_character is None or room_character.room_id != room.id:
                    continue
                room_character.character_id = row.get("character_id")
                room_character.snapshot_json = copy.deepcopy(row.get("snapshot_json") or {})
                room_character.state_json = copy.deepcopy(row.get("state_json") or {})
                room_character.approval_status = str(
                    row.get("approval_status") or "approved"
                )
                session.add(room_character)
            session.execute(delete(ItemInstance).where(ItemInstance.room_id == room.id))
            from datetime import datetime as _dt
            for row in snapshot.get("items") or []:
                if not isinstance(row, dict):
                    continue
                created = row.get("created_at")
                updated = row.get("updated_at")
                item = ItemInstance(
                    id=row.get("id"),
                    room_id=room.id,
                    owner_profile_id=row.get("owner_profile_id"),
                    owner_member_id=row.get("owner_member_id"),
                    container=row.get("container") or "personal",
                    item_type=row.get("item_type") or "session_item",
                    name=row.get("name") or "",
                    description=row.get("description") or "",
                    uses_remaining=row.get("uses_remaining"),
                    effects_json=copy.deepcopy(row.get("effects_json") or []),
                    visibility=row.get("visibility") or "personal",
                    node_id=row.get("node_id"),
                    clue_id=row.get("clue_id"),
                    source_type=row.get("source_type") or "",
                    source_id=row.get("source_id") or "",
                    status=row.get("status") or "active",
                    created_at=_dt.fromisoformat(created) if created else utcnow(),
                    updated_at=_dt.fromisoformat(updated) if updated else None,
                )
                session.add(item)
            self.repo.append_event(
                session,
                room,
                "room.checkpoint.restored",
                "dm",
                "dm",
                "system",
                None,
                {
                    "checkpoint_id": checkpoint_id,
                    "from_seq": target.seq,
                },
                canon=True,
            )
            return self._build_view(session, room, profile_id=profile_id)

    def list_scenes(self, session_id: int, profile_id: int) -> list[dict[str, Any]]:
        """列出当前活跃的分头场景，供玩家加入。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if self.repo.get_member_by_profile(session, room.id, profile_id) is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            state = dict(room.state_json or {})
            scenes = dict(state.get("scene_states") or {})
            scene_json = {}
            scene_row = self.repo.get_scene(session, room.id)
            if scene_row is not None:
                scene_json = scene_row.scene_json or {}
            zone_names = {
                zone.get("id"): zone.get("name", zone.get("id", ""))
                for zone in scene_json.get("zones", [])
            }
            items: list[dict[str, Any]] = []
            for scene_id, scene in scenes.items():
                if not isinstance(scene, dict):
                    continue
                participants = []
                for participant_id in scene.get("participants") or []:
                    member = self.repo.get_member_by_profile(
                        session, room.id, int(participant_id)
                    )
                    if member is None:
                        continue
                    character = self.repo.get_room_character_for_member(
                        session, room.id, member.id
                    )
                    participants.append(
                        {
                            "profile_id": int(participant_id),
                            "name": (
                                str((character.state_json or {}).get("name") or "玩家")
                                if character
                                else "玩家"
                            ),
                        }
                    )
                scene_state = scene.get("state") or {}
                node_id = str(scene_state.get("current_node_id") or "")
                node_title = ""
                for node in (room.run_sheet_json or {}).get("key_nodes", []):
                    if node.get("id") == node_id:
                        node_title = str(node.get("title") or "")
                        break
                zone_id = str(scene.get("scene_id") or "")
                items.append(
                    {
                        "scene_id": scene_id,
                        "scene_name": zone_names.get(zone_id, zone_id),
                        "node_title": node_title,
                        "participants": participants,
                        "joined": any(
                            int(item["profile_id"]) == int(profile_id)
                            for item in participants
                        ),
                    }
                )
            return items

    def join_scene(
        self, session_id: int, profile_id: int, scene_id: str
    ) -> SessionView:
        """加入一个分头场景；如已在其他场景则先归队。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            shared = dict(room.state_json or {})
            scene_row = self.repo.get_scene(session, room.id)
            character = self._member_character(session, room, member)
            _scene_id, _state, shared = self._ensure_solo_scene(
                shared,
                room,
                profile_id,
                join_scene_id=scene_id,
                scene_json=(scene_row.scene_json if scene_row else None) or {},
                participant_name=str(active_sheet(character).get("name") or "玩家"),
            )
            self.repo.update_state(session, room, shared)
            self.repo.append_event(
                session,
                room,
                "party.scene_joined",
                "table",
                "table",
                "player",
                member.id,
                {"profile_id": profile_id, "scene_id": scene_id},
            )
            return self._build_view(session, room, profile_id=profile_id)

    def rejoin_party(self, session_id: int, profile_id: int) -> SessionView:
        """结束单独行动：合并私密线索，删除并行场景，回到共享场景。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            shared = dict(room.state_json or {})
            shared = self._merge_solo_scene(shared, profile_id)
            self.repo.update_state(session, room, shared)
            self.repo.append_event(
                session,
                room,
                "party.rejoined",
                "table",
                "table",
                "player",
                member.id,
                {"profile_id": profile_id},
            )
            return self._build_view(session, room, profile_id=profile_id)

    @staticmethod
    def _secret_lines_for_room(session: Session, room_id: int) -> list[str]:
        """房间内所有角色暗线原文；只用于输出前脱敏，不进入任何 AI 上下文。"""
        secrets: list[str] = []
        rows = session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        ).all()
        for row in rows:
            sheet = active_sheet(row)
            secret = str(sheet.get("secret_line") or "").strip()
            if len(secret) >= 4 and secret not in secrets:
                secrets.append(secret)
        return secrets

    @staticmethod
    def _strip_secrets(text: str, secrets: list[str]) -> str:
        cleaned = str(text or "")
        for secret in secrets:
            if secret and secret in cleaned:
                cleaned = cleaned.replace(secret, "……")
        return cleaned

