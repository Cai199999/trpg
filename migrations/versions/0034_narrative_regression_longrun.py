"""narrative regression suite and long-run regression runs

Revision ID: 0034_narrative_regression_longrun
Revises: 0033_narrative_experience_manual_source
Create Date: 2026-12-24
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0034_narrative_regression_longrun"
down_revision: Union[str, None] = "0033_narrative_experience_manual_source"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    op.create_table(
        "narrative_regression_suite",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "cases_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "[]"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("name", name="uq_narrative_regression_suite_name"),
    )
    op.create_table(
        "narrative_regression_run",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("suite_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="pending"
        ),
        sa.Column(
            "trigger", sa.String(length=24), nullable=False, server_default="manual"
        ),
        sa.Column("baseline_run_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "experience_mode",
            sa.String(length=16),
            nullable=False,
            server_default="active",
        ),
        sa.Column(
            "active_experience_fingerprint",
            sa.String(length=32),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "payload_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column(
            "result_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(op.get_bind(), "{}"),
        ),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_narrative_regression_run_suite_created",
        "narrative_regression_run",
        ["suite_id", "created_at"],
    )
    op.create_index(
        "ix_narrative_regression_run_status_created",
        "narrative_regression_run",
        ["status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_narrative_regression_run_status_created",
        table_name="narrative_regression_run",
    )
    op.drop_index(
        "ix_narrative_regression_run_suite_created",
        table_name="narrative_regression_run",
    )
    op.drop_table("narrative_regression_run")
    op.drop_table("narrative_regression_suite")
