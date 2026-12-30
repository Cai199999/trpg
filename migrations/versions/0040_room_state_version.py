"""room state_version optimistic concurrency column

Revision ID: 0040_room_state_version
Revises: 0039_semantic_review_records
Create Date: 2026-12-30
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0040_room_state_version"
down_revision: Union[str, None] = "0039_semantic_review_records"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("room") as batch:
        batch.add_column(
            sa.Column(
                "state_version",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("room") as batch:
        batch.drop_column("state_version")
