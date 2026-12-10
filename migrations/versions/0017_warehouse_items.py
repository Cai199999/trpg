"""account-level warehouse items

Revision ID: 0017_warehouse_items
Revises: 0016_item_instances
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import text_default

revision: str = "0017_warehouse_items"
down_revision: Union[str, None] = "0016_item_instances"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "warehouse_item",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column(
            "description",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "item_type",
            sa.String(length=16),
            nullable=False,
            server_default="persistent_item",
        ),
        sa.Column("uses_remaining", sa.Integer(), nullable=True),
        sa.Column("effects_json", sa.JSON(), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False, server_default=""),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="active"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_warehouse_item_user_id", "warehouse_item", ["user_id"])
    op.create_index("ix_warehouse_user_status", "warehouse_item", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_warehouse_user_status", table_name="warehouse_item")
    op.drop_index("ix_warehouse_item_user_id", table_name="warehouse_item")
    op.drop_table("warehouse_item")
