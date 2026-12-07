"""真实登录：邮箱 + 密码，签名为 Bearer token。

本轮先做内测级实现：
- PBKDF2 密码哈希，不引入额外依赖；
- HMAC 签名 token（含 uid / exp），不落 session 表；
- 注册时自动创建三条档案；
- 邮箱验证暂不强制，注册后直接可登录。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from sqlalchemy import select

from app.application.mode_agent import deployment_mode
from app.application.profile_service import PROFILE_SLOTS
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.models import (
    Profile,
    User,
    UserIdentity,
    UserPreference,
    utcnow,
)
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

PBKDF2_ITERATIONS = 210_000


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS
    ).hex()
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${digest}"


def _verify_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        algorithm, iterations, salt, expected = stored.split("$", 3)
    except ValueError:
        return False
    if algorithm != "pbkdf2_sha256":
        return False
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt.encode("ascii"),
        int(iterations),
    ).hex()
    return hmac.compare_digest(digest, expected)


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


def issue_token(user_id: int) -> str:
    payload = _b64encode(
        json.dumps(
            {
                "uid": user_id,
                "exp": int(time.time()) + settings.auth_token_days * 86400,
            },
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signature = hmac.new(
        settings.auth_secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    return f"{payload}.{signature}"


def verify_token(token: str) -> int | None:
    try:
        payload, signature = token.split(".", 1)
    except ValueError:
        return None
    expected = hmac.new(
        settings.auth_secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        return None
    try:
        data = json.loads(_b64decode(payload))
    except (ValueError, json.JSONDecodeError):
        return None
    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return int(data.get("uid", 0)) or None


class AuthService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def register(self, email: str, password: str, display_name: str) -> dict[str, Any]:
        email = email.strip()
        normalized = _normalize_email(email)
        if "@" not in normalized or len(normalized) > 255:
            raise GameError("EMAIL_INVALID", "邮箱格式不正确", 422)
        if len(password) < 8:
            raise GameError("PASSWORD_TOO_SHORT", "密码至少 8 位", 422)
        display_name = display_name.strip() or normalized.split("@")[0]
        with db_session() as session:
            existing = session.scalar(
                select(UserIdentity).where(UserIdentity.email_normalized == normalized)
            )
            if existing is not None:
                raise GameError("EMAIL_ALREADY_REGISTERED", "邮箱已注册", 409)
            user = User(
                public_id=secrets.token_hex(6).upper(),
                display_name=display_name[:64],
                status="active",
            )
            session.add(user)
            session.flush()
            session.add(
                UserIdentity(
                    user_id=user.id,
                    provider="email",
                    provider_user_id=normalized,
                    email=email,
                    email_normalized=normalized,
                    password_hash=_hash_password(password),
                    email_verified=True,
                    last_used_at=utcnow(),
                )
            )
            session.add(UserPreference(user_id=user.id))
            mode = deployment_mode()
            for slot, family, label in PROFILE_SLOTS:
                if mode is not None and slot != mode:
                    continue
                session.add(
                    Profile(
                        user_id=user.id,
                        slot=slot,
                        family=family,
                        display_name=f"{display_name[:48]}·{label}",
                        preferences_json={},
                        status="active",
                    )
                )
            session.flush()
            return {
                "token": issue_token(user.id),
                "user": self._user_dict(user),
                "profiles": self._profile_dicts(session, user),
            }

    def login(self, email: str, password: str) -> dict[str, Any]:
        normalized = _normalize_email(email)
        with db_session() as session:
            identity = session.scalar(
                select(UserIdentity).where(UserIdentity.email_normalized == normalized)
            )
            if identity is None or not _verify_password(
                password, identity.password_hash
            ):
                raise GameError("AUTH_INVALID_CREDENTIALS", "邮箱或密码不正确", 401)
            user = session.get(User, identity.user_id)
            if user is None or user.status != "active":
                raise GameError("AUTH_USER_DISABLED", "账号不可用", 403)
            identity.last_used_at = utcnow()
            return {
                "token": issue_token(user.id),
                "user": self._user_dict(user),
                "profiles": self._profile_dicts(session, user),
            }

    def me(self) -> dict[str, Any]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            return {
                "user": self._user_dict(user),
                "profiles": self._profile_dicts(session, user),
            }

    def _user_dict(self, user: User) -> dict[str, Any]:
        return {
            "id": user.id,
            "public_id": user.public_id,
            "display_name": user.display_name,
            "avatar_url": user.avatar_url,
        }

    def _profile_dicts(self, session, user: User) -> list[dict[str, Any]]:
        mode = deployment_mode()
        profiles = list(
            session.scalars(
                select(Profile).where(Profile.user_id == user.id).order_by(Profile.id)
            ).all()
        )
        if mode is not None:
            profiles = [profile for profile in profiles if profile.slot == mode]
        return [
            {
                "id": profile.id,
                "slot": profile.slot,
                "family": profile.family,
                "display_name": profile.display_name,
            }
            for profile in profiles
        ]
