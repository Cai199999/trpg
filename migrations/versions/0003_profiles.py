"""profiles: 账号下的三条独立档案与认证占位表

Revision ID: 0003_profiles
Revises: 0002_ruleset_catalog
Create Date: 2026-12-03
"""

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003_profiles"
down_revision: Union[str, None] = "0002_ruleset_catalog"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")

# 三条固定档案：slot == family == 规则模式。
PROFILE_SLOTS = (
    ("coc", "coc", "CoC 档案"),
    ("dnd", "dnd", "DnD 档案"),
    ("custom", "custom", "自定义档案"),
)


def upgrade() -> None:
    op.create_table(
        "profile",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("user_id", BigIntPK, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("slot", sa.String(16), nullable=False),
        sa.Column("family", sa.String(16), nullable=False),
        sa.Column("display_name", sa.String(64), nullable=False),
        sa.Column("avatar_url", sa.String(255), nullable=True),
        sa.Column("preferences_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "slot", name="uq_profile_user_slot"),
    )
    op.create_index("ix_profile_user_id", "profile", ["user_id"])
    op.create_index("ix_profile_user_status", "profile", ["user_id", "status"])

    op.create_table(
        "user_identity",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("user_id", BigIntPK, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("provider", sa.String(24), nullable=False),
        sa.Column("provider_user_id", sa.String(128), nullable=False),
        sa.Column("email", sa.String(255), nullable=True),
        sa.Column("email_normalized", sa.String(255), nullable=True, unique=True),
        sa.Column("password_hash", sa.String(255), nullable=True),
        sa.Column("email_verified", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "provider", "provider_user_id", name="uq_identity_provider_user"
        ),
    )
    op.create_index("ix_user_identity_user_id", "user_identity", ["user_id"])

    op.create_table(
        "user_preference",
        sa.Column("user_id", BigIntPK, sa.ForeignKey("user.id"), primary_key=True),
        sa.Column(
            "active_profile_id", BigIntPK, sa.ForeignKey("profile.id"), nullable=True
        ),
        sa.Column("language", sa.String(16), nullable=False),
        sa.Column("content_rating", sa.String(16), nullable=False),
        sa.Column("preferred_ruleset", sa.String(32), nullable=True),
        sa.Column("preferred_genre", sa.String(32), nullable=True),
        sa.Column("preferred_difficulty", sa.String(16), nullable=True),
        sa.Column("voice_mode", sa.String(16), nullable=False),
        sa.Column("accessibility_json", sa.JSON(), nullable=False),
        sa.Column("privacy_json", sa.JSON(), nullable=False),
        sa.Column("notification_json", sa.JSON(), nullable=False),
        sa.Column("blocked_tags_json", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "character_revision",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column(
            "character_id", BigIntPK, sa.ForeignKey("character.id"), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("sheet_json", sa.JSON(), nullable=False),
        sa.Column("ruleset_id", sa.String(32), nullable=False),
        sa.Column("ruleset_version", sa.String(16), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("change_note", sa.String(255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "character_id", "version", name="uq_character_revision_version"
        ),
    )
    op.create_index(
        "ix_character_revision_character_id", "character_revision", ["character_id"]
    )

    _backfill_profiles()


def _backfill_profiles() -> None:
    conn = op.get_bind()
    now = datetime.now(timezone.utc)

    user_table = sa.table(
        "user",
        sa.column("id", sa.Integer),
        sa.column("display_name", sa.String),
    )
    profile_table = sa.table(
        "profile",
        sa.column("id", BigIntPK),
        sa.column("user_id", sa.Integer),
        sa.column("slot", sa.String),
        sa.column("family", sa.String),
        sa.column("display_name", sa.String),
        sa.column("preferences_json", sa.JSON),
        sa.column("status", sa.String),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )
    preference_table = sa.table(
        "user_preference",
        sa.column("user_id", sa.Integer),
        sa.column("active_profile_id", sa.Integer),
        sa.column("language", sa.String),
        sa.column("content_rating", sa.String),
        sa.column("voice_mode", sa.String),
        sa.column("accessibility_json", sa.JSON),
        sa.column("privacy_json", sa.JSON),
        sa.column("notification_json", sa.JSON),
        sa.column("blocked_tags_json", sa.JSON),
        sa.column("updated_at", sa.DateTime),
    )
    revision_table = sa.table(
        "character_revision",
        sa.column("character_id", sa.Integer),
        sa.column("version", sa.Integer),
        sa.column("sheet_json", sa.JSON),
        sa.column("ruleset_id", sa.String),
        sa.column("ruleset_version", sa.String),
        sa.column("schema_version", sa.String),
        sa.column("change_note", sa.String),
        sa.column("created_at", sa.DateTime),
    )
    character_table = sa.table(
        "character",
        sa.column("id", sa.Integer),
        sa.column("ruleset_id", sa.String),
        sa.column("schema_version", sa.String),
        sa.column("sheet_json", sa.JSON),
    )

    users = (
        conn.execute(sa.select(user_table.c.id, user_table.c.display_name))
        .mappings()
        .all()
    )
    for user in users:
        custom_profile_id = None
        for slot, family, label in PROFILE_SLOTS:
            conn.execute(
                profile_table.insert().values(
                    user_id=user["id"],
                    slot=slot,
                    family=family,
                    display_name=f"{user['display_name']}·{label}",
                    preferences_json={},
                    status="active",
                    created_at=now,
                    updated_at=now,
                )
            )
            profile_id = conn.execute(
                sa.select(profile_table.c.id).where(
                    profile_table.c.user_id == user["id"],
                    profile_table.c.slot == slot,
                )
            ).scalar_one()
            if slot == "custom":
                custom_profile_id = profile_id
        conn.execute(
            preference_table.insert().values(
                user_id=user["id"],
                active_profile_id=custom_profile_id,
                language="zh-CN",
                content_rating="mature",
                voice_mode="off",
                accessibility_json={},
                privacy_json={},
                notification_json={},
                blocked_tags_json=[],
                updated_at=now,
            )
        )

    characters = (
        conn.execute(
            sa.select(
                character_table.c.id,
                character_table.c.ruleset_id,
                character_table.c.schema_version,
                character_table.c.sheet_json,
            )
        )
        .mappings()
        .all()
    )
    for character in characters:
        ruleset_version = "0.1.0" if character["ruleset_id"] == "d100_core" else "1.0"
        conn.execute(
            revision_table.insert().values(
                character_id=character["id"],
                version=1,
                sheet_json=character["sheet_json"],
                ruleset_id=character["ruleset_id"],
                ruleset_version=ruleset_version,
                schema_version=character["schema_version"],
                change_note="baseline",
                created_at=now,
            )
        )


def downgrade() -> None:
    op.drop_index("ix_character_revision_character_id", table_name="character_revision")
    op.drop_table("character_revision")
    op.drop_table("user_preference")
    op.drop_index("ix_user_identity_user_id", table_name="user_identity")
    op.drop_table("user_identity")
    op.drop_index("ix_profile_user_status", table_name="profile")
    op.drop_index("ix_profile_user_id", table_name="profile")
    op.drop_table("profile")
