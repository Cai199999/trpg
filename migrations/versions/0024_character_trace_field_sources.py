"""character trace field sources

Revision ID: 0024_character_trace_field_sources
Revises: 0023_character_agent_trace
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0024_character_trace_field_sources"
down_revision: Union[str, None] = "0023_character_agent_trace"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("character_agent_trace") as batch:
        batch.add_column(
            sa.Column(
                "field_sources_json",
                sa.JSON(),
                nullable=False,
                server_default=json_default(op.get_bind(), "{}"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("character_agent_trace") as batch:
        batch.drop_column("field_sources_json")
