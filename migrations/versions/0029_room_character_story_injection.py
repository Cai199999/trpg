"""room_character.story_injection for per-room background/secret opt-in

Revision ID: 0029_room_character_story_injection
Revises: 0028_item_owner_member
Create Date: 2026-12-15
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0029_room_character_story_injection"
down_revision: Union[str, None] = "0028_item_owner_member"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("room_character") as batch:
        batch.add_column(
            sa.Column(
                "story_injection",
                sa.String(length=16),
                nullable=False,
                server_default="story_agent",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("room_character") as batch:
        batch.drop_column("story_injection")
