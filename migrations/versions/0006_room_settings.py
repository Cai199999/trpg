"""room settings: visibility / late join / custom card / tags / story source

Revision ID: 0006_room_settings
Revises: 0005_constraints_indexes
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_room_settings"
down_revision: Union[str, None] = "0005_constraints_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "room",
        sa.Column(
            "visibility",
            sa.String(16),
            nullable=False,
            server_default="public",
        ),
    )
    op.add_column(
        "room",
        sa.Column(
            "allow_late_join",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )
    op.add_column(
        "room",
        sa.Column(
            "allow_custom_character",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("1"),
        ),
    )
    op.add_column("room", sa.Column("tags_json", sa.JSON(), nullable=True))
    op.add_column(
        "room",
        sa.Column(
            "story_source",
            sa.String(16),
            nullable=False,
            server_default="preset",
        ),
    )

    room_table = sa.table("room", sa.column("tags_json", sa.JSON))
    op.get_bind().execute(
        sa.update(room_table)
        .where(room_table.c.tags_json.is_(None))
        .values(tags_json=[])
    )


def downgrade() -> None:
    op.drop_column("room", "story_source")
    op.drop_column("room", "tags_json")
    op.drop_column("room", "allow_custom_character")
    op.drop_column("room", "allow_late_join")
    op.drop_column("room", "visibility")
