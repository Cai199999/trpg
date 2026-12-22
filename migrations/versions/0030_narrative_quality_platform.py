"""narrative quality middle platform tables

Revision ID: 0030_narrative_quality_platform
Revises: 0029_room_character_story_injection
Create Date: 2026-12-22
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0030_narrative_quality_platform"
down_revision: Union[str, None] = "0029_room_character_story_injection"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "narrative_artifact",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(length=200), nullable=False, server_default=""),
        sa.Column(
            "source",
            sa.String(length=64),
            nullable=False,
            server_default="uploaded_markdown",
        ),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "metadata_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_narrative_artifact_hash_created",
        "narrative_artifact",
        ["content_hash", "created_at"],
    )
    op.create_table(
        "narrative_evaluation",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("artifact_id", sa.BigInteger(), nullable=False),
        sa.Column("previous_evaluation_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "status", sa.String(length=24), nullable=False, server_default="completed"
        ),
        sa.Column("rubric_version", sa.String(length=48), nullable=False),
        sa.Column("prompt_version", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=100), nullable=False, server_default=""),
        sa.Column("score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("passed", sa.Boolean(), nullable=False, server_default="0"),
        sa.Column(
            "report_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_narrative_eval_artifact_created",
        "narrative_evaluation",
        ["artifact_id", "created_at"],
    )
    op.create_index(
        "ix_narrative_eval_previous",
        "narrative_evaluation",
        ["previous_evaluation_id"],
    )
    op.create_table(
        "narrative_experience",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("evaluation_id", sa.BigInteger(), nullable=False),
        sa.Column("artifact_id", sa.BigInteger(), nullable=False),
        sa.Column("dimension", sa.String(length=48), nullable=False),
        sa.Column("pattern_key", sa.String(length=96), nullable=False),
        sa.Column("constraint_fingerprint", sa.String(length=32), nullable=False),
        sa.Column("pattern", sa.Text(), nullable=False),
        sa.Column("principle", sa.Text(), nullable=False),
        sa.Column("constraint_text", sa.Text(), nullable=False),
        sa.Column("check_hint", sa.Text(), nullable=False),
        sa.Column("occurrences", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "status", sa.String(length=24), nullable=False, server_default="candidate"
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "dimension",
            "pattern_key",
            "constraint_fingerprint",
            name="uq_narrative_experience_key",
        ),
    )
    op.create_index(
        "ix_narrative_experience_dimension",
        "narrative_experience",
        ["dimension", "status"],
    )
    op.create_index(
        "ix_narrative_experience_evaluation_id",
        "narrative_experience",
        ["evaluation_id"],
    )
    op.create_index(
        "ix_narrative_experience_artifact_id",
        "narrative_experience",
        ["artifact_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_narrative_experience_artifact_id", table_name="narrative_experience"
    )
    op.drop_index(
        "ix_narrative_experience_evaluation_id", table_name="narrative_experience"
    )
    op.drop_index(
        "ix_narrative_experience_dimension", table_name="narrative_experience"
    )
    op.drop_table("narrative_experience")
    op.drop_index("ix_narrative_eval_previous", table_name="narrative_evaluation")
    op.drop_index(
        "ix_narrative_eval_artifact_created", table_name="narrative_evaluation"
    )
    op.drop_table("narrative_evaluation")
    op.drop_index(
        "ix_narrative_artifact_hash_created", table_name="narrative_artifact"
    )
    op.drop_table("narrative_artifact")
