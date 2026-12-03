"""version bindings: 房间/角色/快照绑定规则版本与内容包

Revision ID: 0004_version_bindings
Revises: 0003_profiles
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_version_bindings"
down_revision: Union[str, None] = "0003_profiles"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")

# 旧灯塔内容在重构后归属的默认包。
LEGACY_PACK_ID = "custom_lighthouse"
LEGACY_PACK_VERSION = "1.0.0"


def upgrade() -> None:
    # 对局档案：挂 profile，保留规则/内容包版本。
    op.create_table(
        "session_archive",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("user_id", BigIntPK, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("profile_id", BigIntPK, sa.ForeignKey("profile.id"), nullable=False),
        sa.Column("room_id", BigIntPK, sa.ForeignKey("room.id"), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("transcript_json", sa.JSON(), nullable=False),
        sa.Column("character_snapshots_json", sa.JSON(), nullable=False),
        sa.Column("run_sheet_summary", sa.JSON(), nullable=False),
        sa.Column("ruleset_id", sa.String(32), nullable=False),
        sa.Column("ruleset_version", sa.String(16), nullable=False),
        sa.Column("content_pack_id", sa.String(64), nullable=True),
        sa.Column("content_pack_version", sa.String(32), nullable=True),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("profile_id", "room_id", name="uq_archive_profile_room"),
    )
    op.create_index("ix_session_archive_user_id", "session_archive", ["user_id"])
    op.create_index("ix_session_archive_profile_id", "session_archive", ["profile_id"])
    op.create_index("ix_session_archive_room_id", "session_archive", ["room_id"])

    # 角色：档案归属 + 版本 pin + 内容包。
    op.add_column("character", sa.Column("profile_id", BigIntPK, nullable=True))
    op.add_column(
        "character", sa.Column("ruleset_version", sa.String(16), nullable=True)
    )
    op.add_column(
        "character", sa.Column("content_pack_id", sa.String(64), nullable=True)
    )
    op.add_column(
        "character", sa.Column("content_pack_version", sa.String(32), nullable=True)
    )
    op.add_column(
        "character",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "character", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "character", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
    )

    # 房间：锁定规则版本、内容包与模组。
    op.add_column("room", sa.Column("ruleset_version", sa.String(16), nullable=True))
    op.add_column(
        "room", sa.Column("character_schema_version", sa.String(16), nullable=True)
    )
    op.add_column("room", sa.Column("content_pack_id", sa.String(64), nullable=True))
    op.add_column(
        "room", sa.Column("content_pack_version", sa.String(32), nullable=True)
    )
    op.add_column("room", sa.Column("module_id", sa.String(64), nullable=True))
    op.add_column("room", sa.Column("host_profile_id", BigIntPK, nullable=True))
    op.add_column(
        "room", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True)
    )

    # 座位：档案身份。
    op.add_column("room_member", sa.Column("profile_id", BigIntPK, nullable=True))

    # 角色快照：版本 pin + 实时状态。
    op.add_column(
        "room_character", sa.Column("ruleset_id", sa.String(32), nullable=True)
    )
    op.add_column(
        "room_character", sa.Column("ruleset_version", sa.String(16), nullable=True)
    )
    op.add_column(
        "room_character", sa.Column("schema_version", sa.String(16), nullable=True)
    )
    op.add_column(
        "room_character", sa.Column("content_pack_id", sa.String(64), nullable=True)
    )
    op.add_column(
        "room_character",
        sa.Column("content_pack_version", sa.String(32), nullable=True),
    )
    op.add_column("room_character", sa.Column("state_json", sa.JSON(), nullable=True))
    op.add_column(
        "room_character",
        sa.Column("snapshot_locked_at", sa.DateTime(timezone=True), nullable=True),
    )

    # 事件：新事件带版本；历史事件保持 NULL。
    op.add_column("event", sa.Column("ruleset_id", sa.String(32), nullable=True))
    op.add_column("event", sa.Column("ruleset_version", sa.String(16), nullable=True))

    # 场景：模组内字符串 id。
    op.add_column("scene", sa.Column("external_id", sa.String(64), nullable=True))

    _backfill_legacy_rows()


def _backfill_legacy_rows() -> None:
    conn = op.get_bind()

    profile_table = sa.table(
        "profile",
        sa.column("id", sa.Integer),
        sa.column("user_id", sa.Integer),
        sa.column("slot", sa.String),
    )
    character_table = sa.table(
        "character",
        sa.column("id", sa.Integer),
        sa.column("owner_id", sa.Integer),
        sa.column("ruleset_id", sa.String),
        sa.column("ruleset_version", sa.String),
        sa.column("profile_id", sa.Integer),
        sa.column("content_pack_id", sa.String),
        sa.column("content_pack_version", sa.String),
        sa.column("version", sa.Integer),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )
    room_table = sa.table(
        "room",
        sa.column("id", sa.Integer),
        sa.column("host_id", sa.Integer),
        sa.column("ruleset_version", sa.String),
        sa.column("character_schema_version", sa.String),
        sa.column("content_pack_id", sa.String),
        sa.column("content_pack_version", sa.String),
        sa.column("module_id", sa.String),
        sa.column("host_profile_id", sa.Integer),
        sa.column("run_sheet_json", sa.JSON),
        sa.column("created_at", sa.DateTime),
        sa.column("updated_at", sa.DateTime),
    )
    member_table = sa.table(
        "room_member",
        sa.column("id", sa.Integer),
        sa.column("user_id", sa.Integer),
        sa.column("profile_id", sa.Integer),
    )
    room_character_table = sa.table(
        "room_character",
        sa.column("id", sa.Integer),
        sa.column("room_id", sa.Integer),
        sa.column("ruleset_id", sa.String),
        sa.column("ruleset_version", sa.String),
        sa.column("schema_version", sa.String),
        sa.column("content_pack_id", sa.String),
        sa.column("content_pack_version", sa.String),
        sa.column("snapshot_json", sa.JSON),
        sa.column("state_json", sa.JSON),
        sa.column("snapshot_locked_at", sa.DateTime),
        sa.column("created_at", sa.DateTime),
    )
    scene_table = sa.table(
        "scene",
        sa.column("id", sa.Integer),
        sa.column("external_id", sa.String),
        sa.column("scene_json", sa.JSON),
    )

    # user_id -> custom 档案 id；旧角色与旧座位默认归到自定义档案。
    profile_rows = (
        conn.execute(
            sa.select(profile_table.c.id, profile_table.c.user_id, profile_table.c.slot)
        )
        .mappings()
        .all()
    )
    user_profiles: dict[int, dict[str, int]] = {}
    for row in profile_rows:
        user_profiles.setdefault(row["user_id"], {})[row["slot"]] = row["id"]

    def custom_profile(user_id: int | None) -> int | None:
        if user_id is None:
            return None
        slots = user_profiles.get(user_id, {})
        return slots.get("custom") or next(iter(slots.values()), None)

    characters = (
        conn.execute(
            sa.select(
                character_table.c.id,
                character_table.c.owner_id,
                character_table.c.ruleset_id,
                character_table.c.created_at,
            )
        )
        .mappings()
        .all()
    )
    for row in characters:
        conn.execute(
            sa.update(character_table)
            .where(character_table.c.id == row["id"])
            .values(
                profile_id=custom_profile(row["owner_id"]),
                ruleset_version=(
                    "0.1.0" if row["ruleset_id"] == "d100_core" else "1.0"
                ),
                content_pack_id=LEGACY_PACK_ID,
                content_pack_version=LEGACY_PACK_VERSION,
                version=1,
                updated_at=row["created_at"],
            )
        )

    rooms = (
        conn.execute(
            sa.select(
                room_table.c.id,
                room_table.c.host_id,
                room_table.c.run_sheet_json,
                room_table.c.created_at,
            )
        )
        .mappings()
        .all()
    )
    room_pins: dict[int, dict] = {}
    for row in rooms:
        run_sheet = row["run_sheet_json"] or {}
        ruleset = run_sheet.get("ruleset", {})
        pin = {
            "ruleset_id": ruleset.get("id") or "d100_core",
            "ruleset_version": ruleset.get("version") or "0.1.0",
            "character_schema_version": (
                ruleset.get("character_schema_version") or "0.1"
            ),
            "content_pack_id": LEGACY_PACK_ID,
            "content_pack_version": LEGACY_PACK_VERSION,
            "module_id": run_sheet.get("id") or "lighthouse_30",
        }
        room_pins[row["id"]] = pin
        conn.execute(
            sa.update(room_table)
            .where(room_table.c.id == row["id"])
            .values(
                ruleset_version=pin["ruleset_version"],
                character_schema_version=pin["character_schema_version"],
                content_pack_id=pin["content_pack_id"],
                content_pack_version=pin["content_pack_version"],
                module_id=pin["module_id"],
                host_profile_id=custom_profile(row["host_id"]),
                updated_at=row["created_at"],
            )
        )

    members = (
        conn.execute(sa.select(member_table.c.id, member_table.c.user_id))
        .mappings()
        .all()
    )
    for row in members:
        conn.execute(
            sa.update(member_table)
            .where(member_table.c.id == row["id"])
            .values(profile_id=custom_profile(row["user_id"]))
        )

    room_characters = (
        conn.execute(
            sa.select(
                room_character_table.c.id,
                room_character_table.c.room_id,
                room_character_table.c.snapshot_json,
                room_character_table.c.created_at,
            )
        )
        .mappings()
        .all()
    )
    for row in room_characters:
        pin = room_pins.get(row["room_id"], {})
        conn.execute(
            sa.update(room_character_table)
            .where(room_character_table.c.id == row["id"])
            .values(
                ruleset_id=pin.get("ruleset_id"),
                ruleset_version=pin.get("ruleset_version"),
                schema_version=pin.get("character_schema_version"),
                content_pack_id=pin.get("content_pack_id"),
                content_pack_version=pin.get("content_pack_version"),
                state_json=row["snapshot_json"],
                snapshot_locked_at=row["created_at"],
            )
        )

    scenes = (
        conn.execute(sa.select(scene_table.c.id, scene_table.c.scene_json))
        .mappings()
        .all()
    )
    for row in scenes:
        scene_json = row["scene_json"] or {}
        conn.execute(
            sa.update(scene_table)
            .where(scene_table.c.id == row["id"])
            .values(external_id=scene_json.get("id"))
        )


def downgrade() -> None:
    op.drop_column("scene", "external_id")
    op.drop_column("event", "ruleset_version")
    op.drop_column("event", "ruleset_id")
    op.drop_column("room_character", "snapshot_locked_at")
    op.drop_column("room_character", "state_json")
    op.drop_column("room_character", "content_pack_version")
    op.drop_column("room_character", "content_pack_id")
    op.drop_column("room_character", "schema_version")
    op.drop_column("room_character", "ruleset_version")
    op.drop_column("room_character", "ruleset_id")
    op.drop_column("room_member", "profile_id")
    op.drop_column("room", "updated_at")
    op.drop_column("room", "host_profile_id")
    op.drop_column("room", "module_id")
    op.drop_column("room", "content_pack_version")
    op.drop_column("room", "content_pack_id")
    op.drop_column("room", "character_schema_version")
    op.drop_column("room", "ruleset_version")
    op.drop_column("character", "deleted_at")
    op.drop_column("character", "updated_at")
    op.drop_column("character", "version")
    op.drop_column("character", "content_pack_version")
    op.drop_column("character", "content_pack_id")
    op.drop_column("character", "ruleset_version")
    op.drop_column("character", "profile_id")
    op.drop_index("ix_session_archive_room_id", table_name="session_archive")
    op.drop_index("ix_session_archive_profile_id", table_name="session_archive")
    op.drop_index("ix_session_archive_user_id", table_name="session_archive")
    op.drop_table("session_archive")
