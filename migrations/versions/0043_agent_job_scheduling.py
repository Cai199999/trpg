"""agent job persistent scheduling fields

Revision ID: 0043_agent_job_scheduling
Revises: 0042_story_memory_summaries
Create Date: 2026-12-30
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0043_agent_job_scheduling"
down_revision: Union[str, None] = "0042_story_memory_summaries"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("agent_job") as batch:
        batch.add_column(
            sa.Column("priority", sa.Integer(), nullable=False, server_default="100")
        )
        batch.add_column(
            sa.Column(
                "max_attempts", sa.Integer(), nullable=False, server_default="3"
            )
        )
        batch.add_column(
            sa.Column(
                "timeout_seconds", sa.Integer(), nullable=False, server_default="300"
            )
        )
        batch.add_column(
            sa.Column("idempotency_key", sa.String(length=128), nullable=True)
        )
        batch.add_column(
            sa.Column(
                "cancel_requested",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            )
        )
        batch.add_column(sa.Column("result_json", sa.JSON(), nullable=True))
    op.create_index(
        "ix_agent_job_priority_status",
        "agent_job",
        ["status", "priority", "available_at"],
    )
    op.create_unique_constraint(
        "uq_agent_job_idempotency",
        "agent_job",
        ["room_id", "kind", "idempotency_key"],
    )


def downgrade() -> None:
    op.drop_constraint("uq_agent_job_idempotency", "agent_job", type_="unique")
    op.drop_index("ix_agent_job_priority_status", table_name="agent_job")
    with op.batch_alter_table("agent_job") as batch:
        batch.drop_column("result_json")
        batch.drop_column("cancel_requested")
        batch.drop_column("idempotency_key")
        batch.drop_column("timeout_seconds")
        batch.drop_column("max_attempts")
        batch.drop_column("priority")
