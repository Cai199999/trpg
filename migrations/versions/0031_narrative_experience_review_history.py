"""narrative_experience review history

Revision ID: 0031_narrative_experience_review_history
Revises: 0030_narrative_quality_platform
Create Date: 2026-12-22
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0031_narrative_experience_review_history"
down_revision: Union[str, None] = "0030_narrative_quality_platform"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("narrative_experience") as batch:
        batch.add_column(
            sa.Column(
                "review_history_json",
                sa.JSON(),
                nullable=False,
                server_default=json_default(op.get_bind(), "[]"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("narrative_experience") as batch:
        batch.drop_column("review_history_json")
