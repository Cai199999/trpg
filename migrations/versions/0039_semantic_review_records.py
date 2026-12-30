"""semantic review runtime records

Revision ID: 0039_semantic_review_records
Revises: 0038_widen_identity_fields
Create Date: 2026-12-29
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0039_semantic_review_records"
down_revision: Union[str, None] = "0038_widen_identity_fields"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "semantic_review_record",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column("turn_id", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="ok"),
        sa.Column("ok", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("blocked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("issue_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "issue_codes_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column("model", sa.String(length=120), nullable=False, server_default=""),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "revision_applied",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("error", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_semantic_review_room_created",
        "semantic_review_record",
        ["room_id", "created_at"],
    )
    op.create_index(
        "ix_semantic_review_status_created",
        "semantic_review_record",
        ["status", "created_at"],
    )


def downgrade() -> None:
    for index in (
        "ix_semantic_review_status_created",
        "ix_semantic_review_room_created",
    ):
        op.drop_index(index, table_name="semantic_review_record")
    op.drop_table("semantic_review_record")
