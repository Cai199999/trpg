"""constraints & indexes: 档案、版本与座位索引

Revision ID: 0005_constraints_indexes
Revises: 0004_version_bindings
Create Date: 2026-12-03
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0005_constraints_indexes"
down_revision: Union[str, None] = "0004_version_bindings"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_character_profile_id", "character", ["profile_id"])
    op.create_index(
        "ix_character_profile_ruleset_status",
        "character",
        ["profile_id", "ruleset_id", "status"],
    )
    op.create_index("ix_room_host_profile_id", "room", ["host_profile_id"])
    op.create_index("ix_room_member_profile_id", "room_member", ["profile_id"])
    # 同一房间内一个档案只能占一个座位；profile_id 为 NULL 的 AI 成员不受影响。
    op.create_index(
        "uq_room_member_profile",
        "room_member",
        ["room_id", "profile_id"],
        unique=True,
    )
    op.create_index(
        "ix_archive_profile_status_ended",
        "session_archive",
        ["profile_id", "status", "ended_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_archive_profile_status_ended", table_name="session_archive")
    op.drop_index("uq_room_member_profile", table_name="room_member")
    op.drop_index("ix_room_member_profile_id", table_name="room_member")
    op.drop_index("ix_room_host_profile_id", table_name="room")
    op.drop_index("ix_character_profile_ruleset_status", table_name="character")
    op.drop_index("ix_character_profile_id", table_name="character")
