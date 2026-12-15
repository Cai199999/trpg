"""widen item_instance.source_type for inventory source values

Revision ID: 0027_widen_item_source_type
Revises: 0026_room_action_lock
Create Date: 2026-12-15
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027_widen_item_source_type"
down_revision: Union[str, None] = "0026_room_action_lock"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    # character_inventory（19 字符）超出旧 String(16)，MySQL 严格模式下建房失败。
    with op.batch_alter_table("item_instance") as batch:
        batch.alter_column(
            "source_type",
            existing_type=sa.String(length=16),
            type_=sa.String(length=32),
            existing_nullable=False,
            existing_server_default="",
        )


def downgrade() -> None:
    with op.batch_alter_table("item_instance") as batch:
        batch.alter_column(
            "source_type",
            existing_type=sa.String(length=32),
            type_=sa.String(length=16),
            existing_nullable=False,
            existing_server_default="",
        )
