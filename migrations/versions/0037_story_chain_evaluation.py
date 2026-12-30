"""story chain evaluation platform records

Revision ID: 0037_story_chain_evaluation
Revises: 0036_llm_usage_records
Create Date: 2026-12-29
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0037_story_chain_evaluation"
down_revision: Union[str, None] = "0036_llm_usage_records"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "story_chain_evaluation",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column("chain_id", sa.String(length=80), nullable=False, server_default=""),
        sa.Column(
            "parent_chain_id",
            sa.String(length=80),
            nullable=False,
            server_default="",
        ),
        sa.Column("depth", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mode", sa.String(length=24), nullable=False, server_default=""),
        sa.Column(
            "play_mode", sa.String(length=24), nullable=False, server_default=""
        ),
        sa.Column(
            "role_visibility_policy",
            sa.String(length=16),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "source", sa.String(length=32), nullable=False, server_default="runtime"
        ),
        sa.Column("passed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=False, server_default=""),
        sa.Column(
            "hard_gate_failed_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column(
            "report_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_story_chain_eval_room_created",
        "story_chain_evaluation",
        ["room_id", "created_at"],
    )
    op.create_index(
        "ix_story_chain_eval_chain", "story_chain_evaluation", ["chain_id"]
    )
    op.create_index(
        "ix_story_chain_eval_mode_created",
        "story_chain_evaluation",
        ["mode", "created_at"],
    )


def downgrade() -> None:
    for index in (
        "ix_story_chain_eval_mode_created",
        "ix_story_chain_eval_chain",
        "ix_story_chain_eval_room_created",
    ):
        op.drop_index(index, table_name="story_chain_evaluation")
    op.drop_table("story_chain_evaluation")
