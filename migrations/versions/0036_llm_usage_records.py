"""unified llm usage records

Revision ID: 0036_llm_usage_records
Revises: 0035_narrative_governance_playtest
Create Date: 2026-12-28
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0036_llm_usage_records"
down_revision: Union[str, None] = "0035_narrative_governance_playtest"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "llm_usage_record",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column(
            "provider",
            sa.String(length=32),
            nullable=False,
            server_default="openai_compatible",
        ),
        sa.Column("purpose", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("model", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column("profile_id", sa.BigInteger(), nullable=True),
        sa.Column("ref_type", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("ref_id", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "completion_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reasoning_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "metadata_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_llm_usage_created_at", "llm_usage_record", ["created_at"])
    op.create_index(
        "ix_llm_usage_purpose_created",
        "llm_usage_record",
        ["purpose", "created_at"],
    )
    op.create_index(
        "ix_llm_usage_ref", "llm_usage_record", ["ref_type", "ref_id"]
    )
    op.create_index("ix_llm_usage_room", "llm_usage_record", ["room_id"])
    op.create_index(
        "ix_llm_usage_model_created", "llm_usage_record", ["model", "created_at"]
    )


def downgrade() -> None:
    for index in (
        "ix_llm_usage_model_created",
        "ix_llm_usage_room",
        "ix_llm_usage_ref",
        "ix_llm_usage_purpose_created",
        "ix_llm_usage_created_at",
    ):
        op.drop_index(index, table_name="llm_usage_record")
    op.drop_table("llm_usage_record")
