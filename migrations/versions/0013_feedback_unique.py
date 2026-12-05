"""feedback unique per player target dimension

Revision ID: 0013_feedback_unique
Revises: 0012_interaction_analytics
Create Date: 2026-12-05
"""

from typing import Union

from alembic import op

revision: str = "0013_feedback_unique"
down_revision: Union[str, None] = "0012_interaction_analytics"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    # 同一玩家对同一对象的同一维度只保留最新评分，应用层 upsert。
    # SQLite 不支持直接 ALTER TABLE ADD CONSTRAINT，统一走 batch。
    with op.batch_alter_table("feedback") as batch:
        batch.create_unique_constraint(
            "uq_feedback_room_target_dimension",
            [
                "room_id",
                "profile_id_hash",
                "target_type",
                "target_id",
                "dimension",
            ],
        )


def downgrade() -> None:
    with op.batch_alter_table("feedback") as batch:
        batch.drop_constraint("uq_feedback_room_target_dimension", type_="unique")
