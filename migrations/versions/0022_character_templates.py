"""character templates

Revision ID: 0022_character_templates
Revises: 0021_warehouse_profile_isolation
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default, text_default

revision: str = "0022_character_templates"
down_revision: Union[str, None] = "0021_warehouse_profile_isolation"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "character_template",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("label", sa.String(length=64), nullable=False),
        sa.Column(
            "aliases_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column(
            "belief",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "secret_line",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "description",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "source", sa.String(length=16), nullable=False, server_default="builtin"
        ),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="active"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("key", name="uq_character_template_key"),
    )
    op.create_index("ix_character_template_status", "character_template", ["status"])


def downgrade() -> None:
    op.drop_index("ix_character_template_status", table_name="character_template")
    op.drop_table("character_template")
