"""interaction agent debug trace

Revision ID: 0014_agent_debug_trace
Revises: 0013_feedback_unique
Create Date: 2026-12-05
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014_agent_debug_trace"
down_revision: Union[str, None] = "0013_feedback_unique"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    # 单次 batch 内完成所有列变更，避免 SQLite 多次重建表。
    with op.batch_alter_table("interaction_event") as batch:
        # 三个规则游戏 / 内容包 / 模组维度，支持按 Agent 分开调试。
        batch.add_column(
            sa.Column(
                "ruleset_mode",
                sa.String(length=16),
                nullable=False,
                server_default="",
            )
        )
        batch.add_column(
            sa.Column(
                "ruleset_id",
                sa.String(length=32),
                nullable=False,
                server_default="",
            )
        )
        batch.add_column(
            sa.Column(
                "content_pack_id",
                sa.String(length=64),
                nullable=False,
                server_default="",
            )
        )
        batch.add_column(
            sa.Column(
                "module_id",
                sa.String(length=64),
                nullable=False,
                server_default="",
            )
        )
        # 客户端决策耗时与编辑次数。
        batch.add_column(sa.Column("client_decision_ms", sa.Integer(), nullable=True))
        batch.add_column(
            sa.Column("edit_count", sa.Integer(), nullable=False, server_default="0")
        )
        # 节点推进来源：llm / auto / 空。
        batch.add_column(
            sa.Column(
                "resolution_source",
                sa.String(length=16),
                nullable=False,
                server_default="",
            )
        )
        batch.add_column(
            sa.Column(
                "auto_resolved",
                sa.Boolean(),
                nullable=False,
                server_default="0",
            )
        )
        # 单回合 LLM 调用与 token。
        batch.add_column(
            sa.Column("llm_calls", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        batch.add_column(
            sa.Column(
                "completion_tokens",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch.add_column(
            sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0")
        )
        # GM 旁白采纳的 AI 辅助建议（gm.assist 事件 seq）。
        batch.add_column(sa.Column("assist_seq", sa.Integer(), nullable=True))

    op.create_index(
        "ix_interaction_room_ruleset_mode",
        "interaction_event",
        ["room_id", "ruleset_mode"],
    )


def downgrade() -> None:
    op.drop_index("ix_interaction_room_ruleset_mode", table_name="interaction_event")
    with op.batch_alter_table("interaction_event") as batch:
        for name in (
            "assist_seq",
            "total_tokens",
            "completion_tokens",
            "prompt_tokens",
            "llm_calls",
            "auto_resolved",
            "resolution_source",
            "edit_count",
            "client_decision_ms",
            "module_id",
            "content_pack_id",
            "ruleset_id",
            "ruleset_mode",
        ):
            batch.drop_column(name)
