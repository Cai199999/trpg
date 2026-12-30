"""agent runtime runs and checkpoints

Revision ID: 0044_agent_runtime
Revises: 0043_agent_job_scheduling
Create Date: 2026-12-30
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0044_agent_runtime"
down_revision: Union[str, None] = "0043_agent_job_scheduling"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "agent_run",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("room_id", sa.BigInteger(), nullable=False),
        sa.Column("turn_id", sa.String(length=64), nullable=False),
        sa.Column(
            "kind", sa.String(length=32), nullable=False, server_default="action"
        ),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="running"
        ),
        sa.Column(
            "current_node",
            sa.String(length=32),
            nullable=False,
            server_default="load_context",
        ),
        sa.Column(
            "schema_version",
            sa.String(length=32),
            nullable=False,
            server_default="agent_runtime.v1",
        ),
        sa.Column(
            "state_version", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column(
            "checkpoint_seq", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "timeout_seconds", sa.Integer(), nullable=False, server_default="120"
        ),
        sa.Column(
            "cancel_requested",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("lock_owner", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "input_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "state_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column("error_json", sa.JSON(), nullable=True),
        sa.Column(
            "metrics_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "room_id", "turn_id", "kind", name="uq_agent_run_room_turn_kind"
        ),
    )
    op.create_index("ix_agent_run_room_id", "agent_run", ["room_id"])
    op.create_index("ix_agent_run_room_status", "agent_run", ["room_id", "status"])
    op.create_index(
        "ix_agent_run_status_updated", "agent_run", ["status", "updated_at"]
    )
    op.create_table(
        "agent_run_checkpoint",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.BigInteger(), nullable=False),
        sa.Column("room_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "turn_id", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("node", sa.String(length=32), nullable=False),
        sa.Column("event", sa.String(length=32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("state_version", sa.Integer(), nullable=False),
        sa.Column(
            "state_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "artifact_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column("error_json", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "run_id", "seq", name="uq_agent_run_checkpoint_seq"
        ),
    )
    op.create_index(
        "ix_agent_run_checkpoint_run_id",
        "agent_run_checkpoint",
        ["run_id"],
    )
    op.create_index(
        "ix_agent_run_checkpoint_room_id",
        "agent_run_checkpoint",
        ["room_id"],
    )
    op.create_index(
        "ix_agent_run_checkpoint_room",
        "agent_run_checkpoint",
        ["room_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_agent_run_checkpoint_room",
        table_name="agent_run_checkpoint",
    )
    op.drop_index(
        "ix_agent_run_checkpoint_room_id",
        table_name="agent_run_checkpoint",
    )
    op.drop_index(
        "ix_agent_run_checkpoint_run_id",
        table_name="agent_run_checkpoint",
    )
    op.drop_table("agent_run_checkpoint")
    op.drop_index("ix_agent_run_status_updated", table_name="agent_run")
    op.drop_index("ix_agent_run_room_status", table_name="agent_run")
    op.drop_index("ix_agent_run_room_id", table_name="agent_run")
    op.drop_table("agent_run")
