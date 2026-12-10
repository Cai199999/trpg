"""item instances for session/public backpacks

Revision ID: 0016_item_instances
Revises: 0015_turn_snapshots
Create Date: 2026-12-07
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import text_default

revision: str = "0016_item_instances"
down_revision: Union[str, None] = "0015_turn_snapshots"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "item_instance",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("room.id"), nullable=False),
        sa.Column(
            "owner_profile_id",
            sa.BigInteger(),
            sa.ForeignKey("profile.id"),
            nullable=True,
        ),
        sa.Column(
            "container", sa.String(length=16), nullable=False, server_default="personal"
        ),
        sa.Column(
            "item_type",
            sa.String(length=16),
            nullable=False,
            server_default="session_item",
        ),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column(
            "description",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column("uses_remaining", sa.Integer(), nullable=True),
        sa.Column("effects_json", sa.JSON(), nullable=False),
        sa.Column(
            "visibility",
            sa.String(length=16),
            nullable=False,
            server_default="personal",
        ),
        sa.Column("node_id", sa.String(length=64), nullable=True),
        sa.Column("clue_id", sa.String(length=64), nullable=True),
        sa.Column(
            "source_type", sa.String(length=16), nullable=False, server_default=""
        ),
        sa.Column("source_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="active"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_item_instance_room_id", "item_instance", ["room_id"])
    op.create_index(
        "ix_item_instance_owner_profile_id", "item_instance", ["owner_profile_id"]
    )
    op.create_index("ix_item_room_container", "item_instance", ["room_id", "container"])
    op.create_index(
        "ix_item_room_owner", "item_instance", ["room_id", "owner_profile_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_item_room_owner", table_name="item_instance")
    op.drop_index("ix_item_room_container", table_name="item_instance")
    op.drop_index("ix_item_instance_owner_profile_id", table_name="item_instance")
    op.drop_index("ix_item_instance_room_id", table_name="item_instance")
    op.drop_table("item_instance")
