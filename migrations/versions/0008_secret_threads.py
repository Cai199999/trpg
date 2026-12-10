"""secret thread table

Revision ID: 0008_secret_threads
Revises: 0007_character_origin
Create Date: 2026-12-04
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default, text_default

revision: str = "0008_secret_threads"
down_revision: Union[str, None] = "0007_character_origin"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    op.create_table(
        "secret_thread",
        sa.Column(
            "id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
            autoincrement=True,
        ),
        sa.Column("public_id", sa.String(length=32), nullable=False),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("room.id"), nullable=False),
        sa.Column(
            "member_id",
            sa.BigInteger(),
            sa.ForeignKey("room_member.id"),
            nullable=False,
        ),
        sa.Column(
            "profile_id", sa.BigInteger(), sa.ForeignKey("profile.id"), nullable=True
        ),
        sa.Column("scene_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "deadline_node_id",
            sa.String(length=64),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "reason",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "public_summary",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "secret_line",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "options_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column("suggested", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "default_choice", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="open"
        ),
        sa.Column("turn", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("resolution_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("public_id", name="uq_secret_thread_public_id"),
    )
    op.create_index("ix_secret_thread_room_id", "secret_thread", ["room_id"])
    op.create_index("ix_secret_thread_member_id", "secret_thread", ["member_id"])
    op.create_index("ix_secret_thread_profile_id", "secret_thread", ["profile_id"])
    op.create_index(
        "ix_secret_thread_room_status", "secret_thread", ["room_id", "status"]
    )


def downgrade() -> None:
    op.drop_index("ix_secret_thread_room_status", table_name="secret_thread")
    op.drop_index("ix_secret_thread_profile_id", table_name="secret_thread")
    op.drop_index("ix_secret_thread_member_id", table_name="secret_thread")
    op.drop_index("ix_secret_thread_room_id", table_name="secret_thread")
    op.drop_table("secret_thread")
