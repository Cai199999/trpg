"""item_instance.owner_member_id for AI-member personal items

Revision ID: 0028_item_owner_member
Revises: 0027_widen_item_source_type
Create Date: 2026-12-15
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0028_item_owner_member"
down_revision: Union[str, None] = "0027_widen_item_source_type"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("item_instance") as batch:
        batch.add_column(sa.Column("owner_member_id", sa.BigInteger(), nullable=True))
        batch.create_index(
            "ix_item_instance_owner_member_id",
            ["owner_member_id"],
            unique=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("item_instance") as batch:
        batch.drop_index("ix_item_instance_owner_member_id")
        batch.drop_column("owner_member_id")
