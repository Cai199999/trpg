"""P2-2 LLMOps automation tables

Revision ID: 0046_llmops_automation
Revises: 0045_llm_budget_policy
Create Date: 2026-12-31
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

from migrations.defaults import json_default

revision: str = "0046_llmops_automation"
down_revision: Union[str, None] = "0045_llm_budget_policy"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    bind = op.get_bind()
    op.create_table(
        "llmops_dataset_version",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("dataset_key", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "payload_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "status", sa.String(length=16), nullable=False, server_default="active"
        ),
        sa.Column("note", sa.String(length=300), nullable=False, server_default=""),
        sa.Column(
            "created_by", sa.String(length=80), nullable=False, server_default=""
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "dataset_key", "version", name="uq_llmops_dataset_key_version"
        ),
    )
    op.create_index(
        "ix_llmops_dataset_key_status",
        "llmops_dataset_version",
        ["dataset_key", "status"],
    )
    op.create_index(
        "ix_llmops_dataset_digest", "llmops_dataset_version", ["digest"]
    )

    op.create_table(
        "llmops_baseline_version",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("baseline_key", sa.String(length=64), nullable=False),
        sa.Column("version", sa.String(length=32), nullable=False),
        sa.Column("dataset_version_id", sa.BigInteger(), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=False, server_default=""),
        sa.Column(
            "provider", sa.String(length=64), nullable=False, server_default=""
        ),
        sa.Column(
            "mock", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column(
            "source_path", sa.String(length=400), nullable=False, server_default=""
        ),
        sa.Column(
            "metrics_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "thresholds_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column("hard_pass", sa.Boolean(), nullable=True),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("generated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default="candidate",
        ),
        sa.Column("note", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "baseline_key", "version", name="uq_llmops_baseline_key_version"
        ),
    )
    op.create_index(
        "ix_llmops_baseline_key_status",
        "llmops_baseline_version",
        ["baseline_key", "status"],
    )
    op.create_index(
        "ix_llmops_baseline_digest", "llmops_baseline_version", ["digest"]
    )

    op.create_table(
        "llmops_rubric_calibration",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("calibration_key", sa.String(length=120), nullable=False),
        sa.Column(
            "evaluator_model",
            sa.String(length=120),
            nullable=False,
            server_default="",
        ),
        sa.Column(
            "generator_model",
            sa.String(length=120),
            nullable=False,
            server_default="",
        ),
        sa.Column("dataset_version_id", sa.BigInteger(), nullable=True),
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("agreement_rate", sa.Float(), nullable=True),
        sa.Column("mae", sa.Float(), nullable=True),
        sa.Column("winner_agreement", sa.Float(), nullable=True),
        sa.Column(
            "passed", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "isolation_ok", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column(
            "blind", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "visible_only", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "report_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "sample_ids_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "[]"),
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            nullable=False,
            server_default="pending_review",
        ),
        sa.Column("reviewer", sa.String(length=80), nullable=False, server_default=""),
        sa.Column(
            "review_note", sa.String(length=300), nullable=False, server_default=""
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_llmops_rubric_cal_key_created",
        "llmops_rubric_calibration",
        ["calibration_key", "created_at"],
    )
    op.create_index(
        "ix_llmops_rubric_cal_passed",
        "llmops_rubric_calibration",
        ["passed", "status"],
    )

    op.create_table(
        "llmops_canary_experiment",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("experiment_id", sa.String(length=120), nullable=False),
        sa.Column("baseline_version_id", sa.BigInteger(), nullable=True),
        sa.Column("candidate_version_id", sa.BigInteger(), nullable=True),
        sa.Column(
            "baseline_label",
            sa.String(length=64),
            nullable=False,
            server_default="baseline",
        ),
        sa.Column(
            "candidate_label",
            sa.String(length=64),
            nullable=False,
            server_default="candidate",
        ),
        sa.Column("traffic_percent", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "thresholds_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "status", sa.String(length=24), nullable=False, server_default="running"
        ),
        sa.Column(
            "rollback_reason", sa.String(length=300), nullable=False, server_default=""
        ),
        sa.Column("note", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("rolled_back_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("promoted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stopped_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "experiment_id", name="uq_llmops_canary_experiment_id"
        ),
    )
    op.create_index("ix_llmops_canary_status", "llmops_canary_experiment", ["status"])

    op.create_table(
        "llmops_canary_observation",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("experiment_id", sa.String(length=120), nullable=False),
        sa.Column("variant", sa.String(length=64), nullable=False),
        sa.Column("unit_id", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column(
            "hard_failed", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("error", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "metrics_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_llmops_canary_obs_exp_variant",
        "llmops_canary_observation",
        ["experiment_id", "variant"],
    )
    op.create_index(
        "ix_llmops_canary_obs_created", "llmops_canary_observation", ["created_at"]
    )

    op.create_table(
        "llmops_eval_job",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column(
            "payload_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "status", sa.String(length=24), nullable=False, server_default="queued"
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("quota_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("quota_cost_usd", sa.Float(), nullable=False, server_default="0"),
        sa.Column(
            "quota_reason", sa.String(length=300), nullable=False, server_default=""
        ),
        sa.Column("last_error", sa.String(length=600), nullable=False, server_default=""),
        sa.Column("result_json", sa.JSON(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=120), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "idempotency_key", name="uq_llmops_eval_job_idempotency"
        ),
    )
    op.create_index(
        "ix_llmops_eval_job_status_avail",
        "llmops_eval_job",
        ["status", "available_at", "priority"],
    )
    op.create_index(
        "ix_llmops_eval_job_kind_status",
        "llmops_eval_job",
        ["kind", "status"],
    )

    op.create_table(
        "llmops_threshold_review",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column(
            "baseline_key", sa.String(length=64), nullable=False, server_default="all"
        ),
        sa.Column(
            "calibration_snapshot_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "{}"),
        ),
        sa.Column(
            "changes_json",
            sa.JSON(),
            nullable=False,
            server_default=json_default(bind, "[]"),
        ),
        sa.Column(
            "decision", sa.String(length=24), nullable=False, server_default="kept"
        ),
        sa.Column("note", sa.String(length=300), nullable=False, server_default=""),
        sa.Column("reviewer", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_llmops_threshold_review_key_created",
        "llmops_threshold_review",
        ["baseline_key", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_llmops_threshold_review_key_created",
        table_name="llmops_threshold_review",
    )
    op.drop_table("llmops_threshold_review")
    op.drop_index(
        "ix_llmops_eval_job_kind_status", table_name="llmops_eval_job"
    )
    op.drop_index(
        "ix_llmops_eval_job_status_avail", table_name="llmops_eval_job"
    )
    op.drop_table("llmops_eval_job")
    op.drop_index(
        "ix_llmops_canary_obs_created", table_name="llmops_canary_observation"
    )
    op.drop_index(
        "ix_llmops_canary_obs_exp_variant",
        table_name="llmops_canary_observation",
    )
    op.drop_table("llmops_canary_observation")
    op.drop_index("ix_llmops_canary_status", table_name="llmops_canary_experiment")
    op.drop_table("llmops_canary_experiment")
    op.drop_index(
        "ix_llmops_rubric_cal_passed", table_name="llmops_rubric_calibration"
    )
    op.drop_index(
        "ix_llmops_rubric_cal_key_created",
        table_name="llmops_rubric_calibration",
    )
    op.drop_table("llmops_rubric_calibration")
    op.drop_index("ix_llmops_baseline_digest", table_name="llmops_baseline_version")
    op.drop_index(
        "ix_llmops_baseline_key_status", table_name="llmops_baseline_version"
    )
    op.drop_table("llmops_baseline_version")
    op.drop_index("ix_llmops_dataset_digest", table_name="llmops_dataset_version")
    op.drop_index(
        "ix_llmops_dataset_key_status", table_name="llmops_dataset_version"
    )
    op.drop_table("llmops_dataset_version")
