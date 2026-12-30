"""rag retrieval structured logs

Revision ID: 0041_rag_retrieval_logs
Revises: 0040_room_state_version
Create Date: 2026-12-30
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0041_rag_retrieval_logs"
down_revision: Union[str, None] = "0040_room_state_version"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "rag_retrieval_log",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column("turn_id", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("node_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("chain_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("branch_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("trace_id", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("phase", sa.String(length=24), nullable=False, server_default=""),
        sa.Column("scope", sa.String(length=16), nullable=False, server_default="gm"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ok"),
        sa.Column("query", sa.String(length=1000), nullable=False, server_default=""),
        sa.Column(
            "query_normalized",
            sa.String(length=1000),
            nullable=False,
            server_default="",
        ),
        sa.Column("query_hash", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "is_reference", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "candidate_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "injected_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("deduped_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("used_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "lexical_used_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "semantic_used_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("redacted_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "embedding_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("error", sa.String(length=300), nullable=False, server_default=""),
        sa.Column(
            "payload_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_rag_log_room_created", "rag_retrieval_log", ["room_id", "created_at"]
    )
    op.create_index(
        "ix_rag_log_room_turn", "rag_retrieval_log", ["room_id", "turn_id"]
    )
    op.create_index(
        "ix_rag_log_phase_created", "rag_retrieval_log", ["phase", "created_at"]
    )
    op.create_index(
        "ix_rag_log_query_hash", "rag_retrieval_log", ["query_hash"]
    )


def downgrade() -> None:
    for index in (
        "ix_rag_log_query_hash",
        "ix_rag_log_phase_created",
        "ix_rag_log_room_turn",
        "ix_rag_log_room_created",
    ):
        op.drop_index(index, table_name="rag_retrieval_log")
    op.drop_table("rag_retrieval_log")
