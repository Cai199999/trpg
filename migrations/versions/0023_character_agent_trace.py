"""character agent trace

Revision ID: 0023_character_agent_trace
Revises: 0022_character_templates
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0023_character_agent_trace"
down_revision: Union[str, None] = "0022_character_templates"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "character_agent_trace",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column(
            "profile_id", sa.BigInteger(), sa.ForeignKey("profile.id"), nullable=False
        ),
        sa.Column("room_id", sa.Integer(), nullable=True),
        sa.Column("character_id", sa.Integer(), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "source", sa.String(length=24), nullable=False, server_default="model"
        ),
        sa.Column(
            "request_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column(
            "raw_output_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column(
            "sheet_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column(
            "fallback_fields_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column(
            "server_skills_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column("ready", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_character_agent_trace_profile",
        "character_agent_trace",
        ["profile_id", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_character_agent_trace_profile", table_name="character_agent_trace"
    )
    op.drop_table("character_agent_trace")
