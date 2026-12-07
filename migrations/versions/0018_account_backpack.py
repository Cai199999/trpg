"""warehouse_item container: warehouse / backpack

Revision ID: 0018_account_backpack
Revises: 0017_warehouse_items
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0018_account_backpack"
down_revision: Union[str, None] = "0017_warehouse_items"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    op.add_column(
        "warehouse_item",
        sa.Column(
            "container",
            sa.String(length=16),
            nullable=False,
            server_default="warehouse",
        ),
    )
    op.create_index(
        "ix_warehouse_user_container_status",
        "warehouse_item",
        ["user_id", "container", "status"],
    )


def downgrade() -> None:
    op.drop_index("ix_warehouse_user_container_status", table_name="warehouse_item")
    op.drop_column("warehouse_item", "container")
