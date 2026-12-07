"""character adventure count

Revision ID: 0020_character_adventure_count
Revises: 0019_warehouse_events
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0020_character_adventure_count"
down_revision: Union[str, None] = "0019_warehouse_events"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("character") as batch:
        batch.add_column(
            sa.Column(
                "adventure_count",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("character") as batch:
        batch.drop_column("adventure_count")
