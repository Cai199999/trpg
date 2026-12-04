"""档案、账号偏好与角色库查询。"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.infrastructure.db.models import (
    Character,
    Profile,
    User,
    UserPreference,
)


class ProfileRepository:
    def get_user(self, session: Session, user_id: int) -> User | None:
        return session.get(User, user_id)

    def list_profiles(self, session: Session, user_id: int) -> list[Profile]:
        return list(
            session.scalars(
                select(Profile).where(Profile.user_id == user_id).order_by(Profile.id)
            ).all()
        )

    def get_profile(self, session: Session, profile_id: int) -> Profile | None:
        return session.get(Profile, profile_id)

    def get_profile_by_slot(
        self, session: Session, user_id: int, slot: str
    ) -> Profile | None:
        return session.scalar(
            select(Profile).where(Profile.user_id == user_id, Profile.slot == slot)
        )

    def create_profile(
        self,
        session: Session,
        *,
        user_id: int,
        slot: str,
        family: str,
        display_name: str,
        avatar_url: str | None = None,
        preferences: dict | None = None,
    ) -> Profile:
        profile = Profile(
            user_id=user_id,
            slot=slot,
            family=family,
            display_name=display_name,
            avatar_url=avatar_url,
            preferences_json=preferences or {},
            status="active",
        )
        session.add(profile)
        session.flush()
        return profile

    def update_profile(
        self,
        session: Session,
        profile: Profile,
        *,
        display_name: str | None = None,
        avatar_url: str | None = None,
        preferences: dict | None = None,
        updated_at: datetime | None = None,
    ) -> Profile:
        if display_name is not None:
            profile.display_name = display_name
        if avatar_url is not None:
            profile.avatar_url = avatar_url
        if preferences is not None:
            profile.preferences_json = dict(preferences)
        if updated_at is not None:
            profile.updated_at = updated_at
        session.flush()
        return profile

    def get_preference(self, session: Session, user_id: int) -> UserPreference | None:
        return session.get(UserPreference, user_id)

    def create_preference(
        self, session: Session, *, user_id: int, active_profile_id: int | None
    ) -> UserPreference:
        preference = UserPreference(
            user_id=user_id,
            active_profile_id=active_profile_id,
            language="zh-CN",
            content_rating="mature",
            voice_mode="off",
            accessibility_json={},
            privacy_json={},
            notification_json={},
            blocked_tags_json=[],
        )
        session.add(preference)
        session.flush()
        return preference

    def list_characters(self, session: Session, profile_id: int) -> list[Character]:
        return list(
            session.scalars(
                select(Character)
                .where(
                    Character.profile_id == profile_id,
                    Character.status != "deleted",
                )
                .order_by(Character.is_favorite.desc(), Character.id.desc())
            ).all()
        )
