"""story memory hierarchical summaries

Revision ID: 0042_story_memory_summaries
Revises: 0041_rag_retrieval_logs
Create Date: 2026-12-30
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default, text_default

revision: str = "0042_story_memory_summaries"
down_revision: Union[str, None] = "0041_rag_retrieval_logs"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "story_memory_summary",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), nullable=False),
        sa.Column("level", sa.String(length=16), nullable=False, server_default="small"),
        sa.Column("stage_id", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("node_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("act_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("chain_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("branch_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "source",
            sa.String(length=16),
            nullable=False,
            server_default="deterministic",
        ),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="active"),
        sa.Column("text", sa.Text(), nullable=False, server_default=text_default(op.get_bind(), "")),
        sa.Column(
            "summary_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column(
            "evidence_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column(
            "source_event_ids_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column(
            "clue_ids_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column("turn_id", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("turn_from", sa.Integer(), nullable=True),
        sa.Column("turn_to", sa.Integer(), nullable=True),
        sa.Column("redacted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("llm_error", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "room_id",
            "level",
            "stage_id",
            "chain_id",
            "branch_id",
            "version",
            name="uq_story_memory_stage_version",
        ),
    )
    op.create_index(
        "ix_story_memory_room_level_stage",
        "story_memory_summary",
        ["room_id", "level", "stage_id"],
    )
    op.create_index(
        "ix_story_memory_scope",
        "story_memory_summary",
        ["room_id", "chain_id", "branch_id"],
    )
    op.create_index(
        "ix_story_memory_room_created",
        "story_memory_summary",
        ["room_id", "created_at"],
    )


def downgrade() -> None:
    for index in (
        "ix_story_memory_room_created",
        "ix_story_memory_scope",
        "ix_story_memory_room_level_stage",
    ):
        op.drop_index(index, table_name="story_memory_summary")
    op.drop_table("story_memory_summary")
