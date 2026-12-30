"""llm budget policy table

Revision ID: 0045_llm_budget_policy
Revises: 0044_agent_runtime
Create Date: 2026-12-30
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0045_llm_budget_policy"
down_revision: Union[str, None] = "0044_agent_runtime"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "llm_budget_policy",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("scope_type", sa.String(length=16), nullable=False),
        sa.Column(
            "scope_id", sa.String(length=80), nullable=False, server_default=""
        ),
        sa.Column(
            "window", sa.String(length=16), nullable=False, server_default="hour"
        ),
        sa.Column(
            "max_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "max_cost_usd", sa.Float(), nullable=False, server_default="0"
        ),
        sa.Column(
            "enforcement",
            sa.String(length=16),
            nullable=False,
            server_default="warn",
        ),
        sa.Column(
            "degrade_max_tokens",
            sa.Integer(),
            nullable=False,
            server_default="256",
        ),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.true(),
        ),
        sa.Column(
            "note", sa.String(length=300), nullable=False, server_default=""
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "scope_type",
            "scope_id",
            "window",
            name="uq_llm_budget_scope_window",
        ),
    )
    op.create_index(
        "ix_llm_budget_enabled",
        "llm_budget_policy",
        ["enabled", "scope_type"],
    )
    op.create_table(
        "llm_budget_alert",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("policy_id", sa.BigInteger(), nullable=True),
        sa.Column("room_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "trace_id", sa.String(length=80), nullable=False, server_default=""
        ),
        sa.Column(
            "turn_id", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "action", sa.String(length=16), nullable=False, server_default="warn"
        ),
        sa.Column(
            "enforcement",
            sa.String(length=16),
            nullable=False,
            server_default="warn",
        ),
        sa.Column(
            "scope_type", sa.String(length=16), nullable=False, server_default=""
        ),
        sa.Column(
            "scope_id", sa.String(length=80), nullable=False, server_default=""
        ),
        sa.Column(
            "window", sa.String(length=16), nullable=False, server_default=""
        ),
        sa.Column(
            "spent_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "spent_cost_usd", sa.Float(), nullable=False, server_default="0"
        ),
        sa.Column(
            "max_tokens", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column(
            "max_cost_usd", sa.Float(), nullable=False, server_default="0"
        ),
        sa.Column(
            "agent", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "phase", sa.String(length=32), nullable=False, server_default=""
        ),
        sa.Column(
            "model", sa.String(length=120), nullable=False, server_default=""
        ),
        sa.Column(
            "requested_max_tokens",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "effective_max_tokens",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "payload_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_llm_budget_alert_room_created",
        "llm_budget_alert",
        ["room_id", "created_at"],
    )
    op.create_index(
        "ix_llm_budget_alert_trace", "llm_budget_alert", ["trace_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_llm_budget_alert_trace", table_name="llm_budget_alert")
    op.drop_index(
        "ix_llm_budget_alert_room_created", table_name="llm_budget_alert"
    )
    op.drop_table("llm_budget_alert")
    op.drop_index("ix_llm_budget_enabled", table_name="llm_budget_policy")
    op.drop_table("llm_budget_policy")
