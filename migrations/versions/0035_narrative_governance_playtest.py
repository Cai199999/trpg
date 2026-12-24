"""experience attribution, holdout archive and playtest reports

Revision ID: 0035_narrative_governance_playtest
Revises: 0034_narrative_regression_longrun
Create Date: 2026-12-24
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0035_narrative_governance_playtest"
down_revision: Union[str, None] = "0034_narrative_regression_longrun"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "narrative_experience_attribution",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("suite_id", sa.BigInteger(), nullable=False),
        sa.Column("reference_run_id", sa.BigInteger(), nullable=True),
        sa.Column("experience_id", sa.BigInteger(), nullable=False),
        sa.Column("dimension", sa.String(length=48), nullable=False, server_default=""),
        sa.Column("ablation_run_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="completed"),
        sa.Column("contribution_score", sa.Float(), nullable=True),
        sa.Column("score_delta", sa.Float(), nullable=True),
        sa.Column("pass_rate_delta", sa.Float(), nullable=True),
        sa.Column("hard_failed_delta", sa.Integer(), nullable=True),
        sa.Column("decision", sa.String(length=16), nullable=False, server_default=""),
        sa.Column(
            "report_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_narrative_attr_suite_created",
        "narrative_experience_attribution",
        ["suite_id", "created_at"],
    )
    op.create_index(
        "ix_narrative_attr_experience",
        "narrative_experience_attribution",
        ["experience_id"],
    )
    op.create_table(
        "narrative_holdout_archive",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("suite_id", sa.BigInteger(), nullable=False),
        sa.Column("suite_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("epoch", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "cases_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_narrative_holdout_archive_suite",
        "narrative_holdout_archive",
        ["suite_id", "epoch"],
    )
    op.create_table(
        "narrative_playtest_report",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("artifact_id", sa.BigInteger(), nullable=True),
        sa.Column("evaluation_id", sa.BigInteger(), nullable=True),
        sa.Column("regression_run_id", sa.BigInteger(), nullable=True),
        sa.Column("case_id", sa.String(length=64), nullable=False, server_default=""),
        sa.Column("title", sa.String(length=200), nullable=False, server_default=""),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="completed"),
        sa.Column("turns", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("model", sa.String(length=100), nullable=False, server_default=""),
        sa.Column(
            "playtest_version",
            sa.String(length=32),
            nullable=False,
            server_default="playtest.v1",
        ),
        sa.Column(
            "report_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_narrative_playtest_created", "narrative_playtest_report", ["created_at"]
    )
    op.create_index(
        "ix_narrative_playtest_artifact", "narrative_playtest_report", ["artifact_id"]
    )
    op.create_index(
        "ix_narrative_playtest_regression_run",
        "narrative_playtest_report",
        ["regression_run_id"],
    )


def downgrade() -> None:
    for index, table in (
        ("ix_narrative_playtest_regression_run", "narrative_playtest_report"),
        ("ix_narrative_playtest_artifact", "narrative_playtest_report"),
        ("ix_narrative_playtest_created", "narrative_playtest_report"),
    ):
        op.drop_index(index, table_name=table)
    op.drop_table("narrative_playtest_report")
    op.drop_index(
        "ix_narrative_holdout_archive_suite",
        table_name="narrative_holdout_archive",
    )
    op.drop_table("narrative_holdout_archive")
    op.drop_index(
        "ix_narrative_attr_experience",
        table_name="narrative_experience_attribution",
    )
    op.drop_index(
        "ix_narrative_attr_suite_created",
        table_name="narrative_experience_attribution",
    )
    op.drop_table("narrative_experience_attribution")
