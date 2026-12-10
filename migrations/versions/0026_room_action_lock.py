"""cross-process room action lease

Revision ID: 0026_room_action_lock
Revises: 0025_character_trace_cost
Create Date: 2026-12-10
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0026_room_action_lock"
down_revision: Union[str, None] = "0025_character_trace_cost"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    op.create_table(
        "room_action_lock",
        sa.Column(
            "room_id",
            sa.BigInteger().with_variant(sa.Integer, "sqlite"),
            primary_key=True,
        ),
        sa.Column("owner", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acquired_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_room_action_lock_expires",
        "room_action_lock",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_room_action_lock_expires",
        table_name="room_action_lock",
    )
    op.drop_table("room_action_lock")
