"""narrative_experience manual curation source

Revision ID: 0033_narrative_experience_manual_source
Revises: 0032_narrative_quality_jobs
Create Date: 2026-12-22
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0033_narrative_experience_manual_source"
down_revision: Union[str, None] = "0032_narrative_quality_jobs"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("narrative_experience") as batch:
        batch.alter_column(
            "evaluation_id", existing_type=sa.BigInteger(), nullable=True
        )
        batch.alter_column(
            "artifact_id", existing_type=sa.BigInteger(), nullable=True
        )
        batch.add_column(
            sa.Column(
                "source",
                sa.String(length=24),
                nullable=False,
                server_default="evaluation",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("narrative_experience") as batch:
        batch.drop_column("source")
        batch.alter_column(
            "artifact_id", existing_type=sa.BigInteger(), nullable=False
        )
        batch.alter_column(
            "evaluation_id", existing_type=sa.BigInteger(), nullable=False
        )
