"""档案用例：保证一个账号下三条隔离档案，并支持切换。

本轮仍使用 demo 用户；后续接入真实登录时，只需替换“当前用户”的来源，
档案与角色库的隔离逻辑不变。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.mode_agent import deployment_mode, ensure_profile_mode
from app.domain.character_visibility import visible_characters
from app.domain.errors import GameError
from app.infrastructure.db.models import (
    Profile,
    Room,
    RoomCharacter,
    RoomMember,
    User,
    utcnow,
)
from app.infrastructure.db.repositories.profile import ProfileRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

# slot, family, 显示后缀
PROFILE_SLOTS = (
    ("coc", "coc", "CoC"),
    ("dnd", "dnd", "DnD"),
    ("custom", "custom", "自定义"),
)
DEFAULT_SLOT = "custom"


class ProfileService:
    def __init__(
        self,
        repo: ProfileRepository | None = None,
        game_repo: GameRepository | None = None,
    ) -> None:
        self.repo = repo or ProfileRepository()
        self.game_repo = game_repo or GameRepository()

    def ensure_profiles(self) -> list[dict[str, Any]]:
        with db_session() as session:
            user = self.game_repo.get_or_create_demo_user(session)
            profiles = self._ensure_for_user(session, user)
            return [self._to_dict(profile) for profile in profiles]

    def me(self, requested_profile_id: int | None = None) -> dict[str, Any]:
        with db_session() as session:
            user = self.game_repo.get_or_create_demo_user(session)
            profiles = self._ensure_for_user(session, user)
            active = self._select_profile(session, user, profiles, requested_profile_id)
            return {
                "user": self._user_dict(user),
                "active_profile": self._to_dict(active),
                "profiles": [self._to_dict(profile) for profile in profiles],
            }

    def list_profiles(self) -> list[dict[str, Any]]:
        return self.ensure_profiles()

    def set_active_profile(self, profile_id: int) -> dict[str, Any]:
        with db_session() as session:
            user = self.game_repo.get_or_create_demo_user(session)
            profile = self._require_owned_profile(session, user, profile_id)
            preference = self.repo.get_preference(session, user.id)
            if preference is None:
                preference = self.repo.create_preference(
                    session, user_id=user.id, active_profile_id=profile.id
                )
            preference.active_profile_id = profile.id
            preference.updated_at = utcnow()
            return self._to_dict(profile)

    def update_profile(
        self,
        profile_id: int,
        *,
        display_name: str | None = None,
        avatar_url: str | None = None,
        preferences: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with db_session() as session:
            user = self.game_repo.get_or_create_demo_user(session)
            profile = self._require_owned_profile(session, user, profile_id)
            self.repo.update_profile(
                session,
                profile,
                display_name=display_name,
                avatar_url=avatar_url,
                preferences=preferences,
                updated_at=utcnow(),
            )
            return self._to_dict(profile)

    def list_characters(
        self, profile_id: int, room_id: int | None = None
    ) -> list[dict[str, Any]]:
        with db_session() as session:
            user = self.game_repo.get_or_create_demo_user(session)
            profile = self._require_owned_profile(session, user, profile_id)
            characters = self.repo.list_characters(session, profile.id)
            linked: set[int] = set()
            if room_id:
                member = session.scalar(
                    select(RoomMember).where(
                        RoomMember.room_id == room_id,
                        RoomMember.profile_id == profile.id,
                    )
                )
                if member is not None:
                    linked = {
                        int(character_id)
                        for character_id in session.scalars(
                            select(RoomCharacter.character_id).where(
                                RoomCharacter.room_id == room_id,
                                RoomCharacter.character_id.is_not(None),
                            )
                        ).all()
                        if character_id
                    }
            characters = visible_characters(characters, linked)
            return [
                self._character_dict(character, session=session)
                for character in characters
            ]

    def _visible_slots(self) -> tuple[tuple[str, str, str], ...]:
        mode = deployment_mode()
        if mode is None:
            return PROFILE_SLOTS
        return tuple(item for item in PROFILE_SLOTS if item[0] == mode)

    def _ensure_for_user(self, session: Session, user: User) -> list[Profile]:
        profiles: list[Profile] = []
        for slot, family, label in self._visible_slots():
            profile = self.repo.get_profile_by_slot(session, user.id, slot)
            if profile is None:
                profile = self.repo.create_profile(
                    session,
                    user_id=user.id,
                    slot=slot,
                    family=family,
                    display_name=f"{user.display_name}·{label}",
                )
            profiles.append(profile)

        preference = self.repo.get_preference(session, user.id)
        default_profile = next(
            (
                profile
                for profile in profiles
                if profile.slot == (deployment_mode() or DEFAULT_SLOT)
            ),
            profiles[0],
        )
        if preference is None:
            self.repo.create_preference(
                session,
                user_id=user.id,
                active_profile_id=default_profile.id,
            )
        elif preference.active_profile_id is None:
            preference.active_profile_id = default_profile.id
        return profiles

    def _select_profile(
        self,
        session: Session,
        user: User,
        profiles: list[Profile],
        requested_profile_id: int | None,
    ) -> Profile:
        if requested_profile_id is not None:
            for profile in profiles:
                if profile.id == requested_profile_id:
                    return profile
            raise GameError(
                "PROFILE_NOT_FOUND",
                f"档案不存在或不属于当前账号：{requested_profile_id}",
                404,
            )
        preference = self.repo.get_preference(session, user.id)
        if preference and preference.active_profile_id:
            for profile in profiles:
                if profile.id == preference.active_profile_id:
                    return profile
        return next(
            (
                profile
                for profile in profiles
                if profile.slot == (deployment_mode() or DEFAULT_SLOT)
            ),
            profiles[0],
        )

    def _require_owned_profile(
        self, session: Session, user: User, profile_id: int
    ) -> Profile:
        profile = self.repo.get_profile(session, profile_id)
        if profile is None or profile.user_id != user.id:
            raise GameError(
                "PROFILE_NOT_FOUND",
                f"档案不存在或不属于当前账号：{profile_id}",
                404,
            )
        ensure_profile_mode(profile)
        return profile

    def _user_dict(self, user: User) -> dict[str, Any]:
        return {
            "id": user.id,
            "public_id": user.public_id,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
        }

    def _to_dict(self, profile: Profile) -> dict[str, Any]:
        return {
            "id": profile.id,
            "slot": profile.slot,
            "family": profile.family,
            "display_name": profile.display_name,
            "avatar_url": profile.avatar_url,
            "preferences": profile.preferences_json or {},
            "status": profile.status,
        }

    def _character_dict(
        self, character, session: Session | None = None
    ) -> dict[str, Any]:
        sheet = character.sheet_json or {}
        last_adventure = None
        if session is not None:
            last = session.execute(
                select(RoomCharacter, Room)
                .join(Room, Room.id == RoomCharacter.room_id)
                .where(RoomCharacter.character_id == character.id)
                .order_by(Room.id.desc())
                .limit(1)
            ).first()
            if last is not None:
                room = last[1]
                last_adventure = {
                    "room_id": room.id,
                    "title": room.title,
                    "status": room.status,
                    "started_at": (
                        room.started_at.isoformat() if room.started_at else None
                    ),
                    "ended_at": room.ended_at.isoformat() if room.ended_at else None,
                }
        background = sheet.get("background")
        if isinstance(background, dict):
            background_text = str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
        elif isinstance(background, str):
            background_text = background
        else:
            background_text = str(sheet.get("story", "") or "")
        return {
            "id": character.id,
            "name": character.name,
            "ruleset_id": character.ruleset_id,
            "ruleset_version": character.ruleset_version,
            "schema_version": character.schema_version,
            "content_pack_id": character.content_pack_id,
            "content_pack_version": character.content_pack_version,
            "status": character.status,
            "adventure_count": int(character.adventure_count or 0),
            "version": character.version,
            "origin": character.origin or "lobby",
            "tags": list(character.tags_json or []),
            "retained": "retained" in set(character.tags_json or []),
            "favorite": bool(character.is_favorite),
            "avatar": sheet.get("avatar"),
            "last_adventure": last_adventure,
            "occupation": sheet.get("occupation") or sheet.get("class") or "",
            "background": background_text,
        }
