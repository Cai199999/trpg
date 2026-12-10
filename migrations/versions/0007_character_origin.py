"""character origin & retained tags

Revision ID: 0007_character_origin
Revises: 0006_room_settings
Create Date: 2026-12-04
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0007_character_origin"
down_revision: Union[str, None] = "0006_room_settings"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("character") as batch:
        batch.add_column(
            sa.Column(
                "origin",
                sa.String(length=16),
                nullable=False,
                server_default="lobby",
            )
        )
        batch.add_column(
            sa.Column(
                "tags_json",
                sa.JSON(),
                nullable=False,
                server_default=json_default(op.get_bind(), "[]"),
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("character") as batch:
        batch.drop_column("tags_json")
        batch.drop_column("origin")
