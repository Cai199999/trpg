"""baseline: 与重构前 7 张表完全一致

Revision ID: 0001_baseline
Revises:
Create Date: 2026-12-03

该迁移是“冻结基线”：
- 新库从空库升级时按此建表；
- 已有 data/trpg.db（无 alembic_version）先 stamp 到此版本，再升级后续迁移；
- 后续修改模型不得回头改本文件。
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0001_baseline"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# SQLite 自增需要 INTEGER PRIMARY KEY，MySQL 用 BIGINT AUTO_INCREMENT。
BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "user",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("public_id", sa.String(12), nullable=False, unique=True),
        sa.Column("display_name", sa.String(64), nullable=False),
        sa.Column("avatar_url", sa.String(255), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "room",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("code", sa.String(8), nullable=False, unique=True),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("host_id", BigIntPK, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("dm_mode", sa.Boolean(), nullable=False),
        sa.Column("difficulty", sa.String(16), nullable=False),
        sa.Column("ruleset_id", sa.String(32), nullable=False),
        sa.Column("min_players", sa.Integer(), nullable=False),
        sa.Column("recommended_players", sa.Integer(), nullable=False),
        sa.Column("max_players", sa.Integer(), nullable=False),
        sa.Column("time_target_min", sa.Integer(), nullable=False),
        sa.Column("run_sheet_json", sa.JSON(), nullable=False),
        sa.Column("state_json", sa.JSON(), nullable=False),
        sa.Column("last_event_seq", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "room_member",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", BigIntPK, sa.ForeignKey("room.id"), nullable=False),
        sa.Column("user_id", BigIntPK, sa.ForeignKey("user.id"), nullable=True),
        sa.Column("role", sa.String(16), nullable=False),
        sa.Column("is_ai", sa.Boolean(), nullable=False),
        sa.Column("seat_no", sa.Integer(), nullable=False),
        sa.Column("ready", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("room_id", "seat_no", name="uq_room_member_seat"),
    )
    op.create_index("ix_room_member_room_id", "room_member", ["room_id"])

    op.create_table(
        "character",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("owner_id", BigIntPK, sa.ForeignKey("user.id"), nullable=False),
        sa.Column("ruleset_id", sa.String(32), nullable=False),
        sa.Column("schema_version", sa.String(16), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("sheet_json", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_character_owner_id", "character", ["owner_id"])

    op.create_table(
        "room_character",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", BigIntPK, sa.ForeignKey("room.id"), nullable=False),
        sa.Column(
            "member_id", BigIntPK, sa.ForeignKey("room_member.id"), nullable=False
        ),
        sa.Column(
            "character_id", BigIntPK, sa.ForeignKey("character.id"), nullable=True
        ),
        sa.Column("snapshot_json", sa.JSON(), nullable=False),
        sa.Column("approval_status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("room_id", "member_id", name="uq_room_character_member"),
    )
    op.create_index("ix_room_character_room_id", "room_character", ["room_id"])

    op.create_table(
        "event",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", BigIntPK, sa.ForeignKey("room.id"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("channel", sa.String(8), nullable=False),
        sa.Column("visibility", sa.String(24), nullable=False),
        sa.Column("author_type", sa.String(16), nullable=False),
        sa.Column("author_id", BigIntPK, nullable=True),
        sa.Column("canon", sa.Boolean(), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("room_id", "seq", name="uq_event_room_seq"),
    )
    op.create_index("ix_event_room_id", "event", ["room_id"])
    op.create_index("ix_event_room_type_seq", "event", ["room_id", "type", "seq"])

    op.create_table(
        "scene",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", BigIntPK, sa.ForeignKey("room.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("map_mode", sa.String(16), nullable=False),
        sa.Column("scene_json", sa.JSON(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_scene_room_id", "scene", ["room_id"])


def downgrade() -> None:
    op.drop_index("ix_scene_room_id", table_name="scene")
    op.drop_table("scene")
    op.drop_index("ix_event_room_type_seq", table_name="event")
    op.drop_index("ix_event_room_id", table_name="event")
    op.drop_table("event")
    op.drop_index("ix_room_character_room_id", table_name="room_character")
    op.drop_table("room_character")
    op.drop_index("ix_character_owner_id", table_name="character")
    op.drop_table("character")
    op.drop_index("ix_room_member_room_id", table_name="room_member")
    op.drop_table("room_member")
    op.drop_table("room")
    op.drop_table("user")
