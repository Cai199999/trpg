"""大厅房间列表查询。"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.infrastructure.db.models import Profile, Room, RoomMember


class LobbyRepository:
    def list_open_rooms(
        self, session: Session, ruleset_id: str, limit: int = 20
    ) -> list[dict]:
        rooms = list(
            session.scalars(
                select(Room)
                .where(
                    Room.ruleset_id == ruleset_id,
                    Room.status.in_(("lobby", "playing")),
                )
                .order_by(Room.created_at.desc())
                .limit(limit)
            ).all()
        )
        if not rooms:
            return []

        room_ids = [room.id for room in rooms]
        counts = dict(
            session.execute(
                select(RoomMember.room_id, func.count(RoomMember.id))
                .where(RoomMember.room_id.in_(room_ids))
                .group_by(RoomMember.room_id)
            ).all()
        )
        host_ids = {room.host_profile_id for room in rooms if room.host_profile_id}
        hosts: dict[int, str] = {}
        if host_ids:
            for profile in session.scalars(
                select(Profile).where(Profile.id.in_(host_ids))
            ).all():
                hosts[profile.id] = profile.display_name

        return [
            {
                "id": room.id,
                "code": room.code,
                "title": room.title,
                "status": room.status,
                "ruleset_id": room.ruleset_id,
                "ruleset_version": room.ruleset_version,
                "module_id": room.module_id,
                "difficulty": room.difficulty,
                "min_players": room.min_players,
                "max_players": room.max_players,
                "member_count": counts.get(room.id, 0),
                "tags": list((room.state_json or {}).get("tags", [])),
                "host_profile_id": room.host_profile_id,
                "host_name": hosts.get(room.host_profile_id, "未知房主"),
                "created_at": (room.created_at.isoformat() if room.created_at else ""),
            }
            for room in rooms
        ]
