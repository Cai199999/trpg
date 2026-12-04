"""character favorite

Revision ID: 0011_character_favorite
Revises: 0010_agent_job_locks
Create Date: 2026-12-04
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011_character_favorite"
down_revision: Union[str, None] = "0010_agent_job_locks"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    op.add_column(
        "character",
        sa.Column(
            "is_favorite",
            sa.Boolean(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    op.drop_column("character", "is_favorite")
