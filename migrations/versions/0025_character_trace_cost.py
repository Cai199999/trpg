"""character trace latency and cost

Revision ID: 0025_character_trace_cost
Revises: 0024_character_trace_field_sources
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0025_character_trace_cost"
down_revision: Union[str, None] = "0024_character_trace_field_sources"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("character_agent_trace") as batch:
        batch.add_column(
            sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column(
                "completion_tokens", sa.Integer(), nullable=False, server_default="0"
            )
        )
        batch.add_column(
            sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0")
        )


def downgrade() -> None:
    with op.batch_alter_table("character_agent_trace") as batch:
        batch.drop_column("cost_usd")
        batch.drop_column("total_tokens")
        batch.drop_column("completion_tokens")
        batch.drop_column("prompt_tokens")
        batch.drop_column("latency_ms")
