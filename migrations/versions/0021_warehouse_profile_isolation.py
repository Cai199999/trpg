"""warehouse profile isolation

Revision ID: 0021_warehouse_profile_isolation
Revises: 0020_character_adventure_count
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0021_warehouse_profile_isolation"
down_revision: Union[str, None] = "0020_character_adventure_count"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("warehouse_item") as batch:
        batch.add_column(sa.Column("profile_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_warehouse_item_profile_id", "warehouse_item", ["profile_id"])
    op.create_index(
        "ix_warehouse_profile_container_status",
        "warehouse_item",
        ["profile_id", "container", "status"],
    )
    op.create_index(
        "ix_warehouse_event_profile_created",
        "warehouse_event",
        ["profile_id", "created_at"],
    )

    # 旧数据没有档案归属：归到该账号最早创建的档案，避免静默跨档案共享。
    op.execute(
        """
        UPDATE warehouse_item
        SET profile_id = (
            SELECT p.id FROM profile p
            WHERE p.user_id = warehouse_item.user_id
            ORDER BY p.id
            LIMIT 1
        )
        WHERE profile_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE warehouse_event
        SET profile_id = (
            SELECT p.id FROM profile p
            WHERE p.user_id = warehouse_event.user_id
            ORDER BY p.id
            LIMIT 1
        )
        WHERE profile_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index("ix_warehouse_event_profile_created", table_name="warehouse_event")
    op.drop_index("ix_warehouse_profile_container_status", table_name="warehouse_item")
    op.drop_index("ix_warehouse_item_profile_id", table_name="warehouse_item")
    with op.batch_alter_table("warehouse_item") as batch:
        batch.drop_column("profile_id")
