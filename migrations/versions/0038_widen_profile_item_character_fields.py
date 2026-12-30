"""widen profile/item/character string fields for MySQL strict mode

Revision ID: 0038_widen_identity_fields
Revises: 0037_story_chain_evaluation
Create Date: 2026-12-29
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0038_widen_identity_fields"
down_revision: Union[str, None] = "0037_story_chain_evaluation"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    with op.batch_alter_table("profile") as batch:
        batch.alter_column(
            "slot",
            existing_type=sa.String(length=16),
            type_=sa.String(length=64),
            existing_nullable=False,
        )
        batch.alter_column(
            "family",
            existing_type=sa.String(length=16),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
    with op.batch_alter_table("character") as batch:
        batch.alter_column(
            "status",
            existing_type=sa.String(length=16),
            type_=sa.String(length=32),
            existing_nullable=False,
        )
    with op.batch_alter_table("item_instance") as batch:
        batch.alter_column(
            "visibility",
            existing_type=sa.String(length=16),
            type_=sa.String(length=64),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("item_instance") as batch:
        batch.alter_column(
            "visibility",
            existing_type=sa.String(length=64),
            type_=sa.String(length=16),
            existing_nullable=False,
        )
    with op.batch_alter_table("character") as batch:
        batch.alter_column(
            "status",
            existing_type=sa.String(length=32),
            type_=sa.String(length=16),
            existing_nullable=False,
        )
    with op.batch_alter_table("profile") as batch:
        batch.alter_column(
            "family",
            existing_type=sa.String(length=32),
            type_=sa.String(length=16),
            existing_nullable=False,
        )
        batch.alter_column(
            "slot",
            existing_type=sa.String(length=64),
            type_=sa.String(length=16),
            existing_nullable=False,
        )
