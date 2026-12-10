"""interaction analytics and feedback

Revision ID: 0012_interaction_analytics
Revises: 0011_character_favorite
Create Date: 2026-12-05
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default, text_default

revision: str = "0012_interaction_analytics"
down_revision: Union[str, None] = "0011_character_favorite"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "interaction_event",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("room.id"), nullable=False),
        sa.Column("turn_id", sa.String(length=32), nullable=False, server_default=""),
        sa.Column("mode", sa.String(length=16), nullable=False, server_default="ai_gm"),
        sa.Column("node_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column(
            "profile_id_hash", sa.String(length=32), nullable=False, server_default=""
        ),
        sa.Column("input_type", sa.String(length=24), nullable=False),
        sa.Column(
            "action_text",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column(
            "options_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column(
            "selected_option",
            sa.String(length=255),
            nullable=False,
            server_default="",
        ),
        sa.Column("selected_index", sa.Integer(), nullable=True),
        sa.Column("source_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("decision_ms", sa.Integer(), nullable=True),
        sa.Column("response_ms", sa.Integer(), nullable=True),
        sa.Column("narration_seq", sa.Integer(), nullable=True),
        sa.Column(
            "check_outcome",
            sa.String(length=24),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "node_resolved",
            sa.Boolean(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("fallback", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("repeated", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_interaction_event_room_id", "interaction_event", ["room_id"])
    op.create_index(
        "ix_interaction_event_created_at", "interaction_event", ["created_at"]
    )
    op.create_index(
        "ix_interaction_room_created",
        "interaction_event",
        ["room_id", "created_at"],
    )
    op.create_index(
        "ix_interaction_room_type",
        "interaction_event",
        ["room_id", "input_type"],
    )

    op.create_table(
        "feedback",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("room.id"), nullable=False),
        sa.Column(
            "profile_id_hash", sa.String(length=32), nullable=False, server_default=""
        ),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("target_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("dimension", sa.String(length=32), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column(
            "comment",
            sa.Text(),
            nullable=False,
            server_default=text_default(op.get_bind()),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_feedback_room_id", "feedback", ["room_id"])
    op.create_index("ix_feedback_profile_id_hash", "feedback", ["profile_id_hash"])
    op.create_index("ix_feedback_created_at", "feedback", ["created_at"])
    op.create_index(
        "ix_feedback_room_target",
        "feedback",
        ["room_id", "target_type", "target_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_feedback_room_target", table_name="feedback")
    op.drop_index("ix_feedback_created_at", table_name="feedback")
    op.drop_index("ix_feedback_profile_id_hash", table_name="feedback")
    op.drop_index("ix_feedback_room_id", table_name="feedback")
    op.drop_table("feedback")

    op.drop_index("ix_interaction_room_type", table_name="interaction_event")
    op.drop_index("ix_interaction_room_created", table_name="interaction_event")
    op.drop_index("ix_interaction_event_created_at", table_name="interaction_event")
    op.drop_index("ix_interaction_event_room_id", table_name="interaction_event")
    op.drop_table("interaction_event")
