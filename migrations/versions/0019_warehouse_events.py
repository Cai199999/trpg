"""warehouse account item audit events

Revision ID: 0019_warehouse_events
Revises: 0018_account_backpack
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0019_warehouse_events"
down_revision: Union[str, None] = "0018_account_backpack"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "warehouse_event",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("item_id", sa.BigInteger(), nullable=True),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column(
            "from_container",
            sa.String(length=16),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "to_container",
            sa.String(length=16),
            nullable=False,
            server_default="",
        ),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column("profile_id", sa.BigInteger(), nullable=True),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_warehouse_event_user_id", "warehouse_event", ["user_id"])
    op.create_index(
        "ix_warehouse_event_user_created",
        "warehouse_event",
        ["user_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_warehouse_event_user_created", table_name="warehouse_event")
    op.drop_index("ix_warehouse_event_user_id", table_name="warehouse_event")
    op.drop_table("warehouse_event")
