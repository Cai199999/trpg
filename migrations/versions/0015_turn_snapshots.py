"""turn debug snapshots

Revision ID: 0015_turn_snapshots
Revises: 0014_agent_debug_trace
Create Date: 2026-12-05
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015_turn_snapshots"
down_revision: Union[str, None] = "0014_agent_debug_trace"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "turn_snapshot",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column(
            "room_id", sa.BigInteger(), sa.ForeignKey("room.id"), nullable=False
        ),
        sa.Column("turn_id", sa.String(length=32), nullable=False, server_default=""),
        sa.Column(
            "mode", sa.String(length=16), nullable=False, server_default="ai_gm"
        ),
        sa.Column(
            "ruleset_mode",
            sa.String(length=16),
            nullable=False,
            server_default="",
        ),
        sa.Column("node_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "intent_label",
            sa.String(length=32),
            nullable=False,
            server_default="unclassified",
        ),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_turn_snapshot_room_id", "turn_snapshot", ["room_id"])
    op.create_index(
        "ix_turn_snapshot_created_at", "turn_snapshot", ["created_at"]
    )
    op.create_index(
        "ix_turn_snapshot_room_created",
        "turn_snapshot",
        ["room_id", "created_at"],
    )
    op.create_index(
        "ix_turn_snapshot_room_turn",
        "turn_snapshot",
        ["room_id", "turn_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_turn_snapshot_room_turn", table_name="turn_snapshot")
    op.drop_index("ix_turn_snapshot_room_created", table_name="turn_snapshot")
    op.drop_index("ix_turn_snapshot_created_at", table_name="turn_snapshot")
    op.drop_index("ix_turn_snapshot_room_id", table_name="turn_snapshot")
    op.drop_table("turn_snapshot")
