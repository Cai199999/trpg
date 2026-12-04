"""agent job claim locks

Revision ID: 0010_agent_job_locks
Revises: 0009_agent_jobs
Create Date: 2026-12-04
"""

from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010_agent_job_locks"
down_revision: Union[str, None] = "0009_agent_jobs"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None


def upgrade() -> None:
    op.add_column("agent_job", sa.Column("locked_by", sa.String(length=64)))
    op.add_column("agent_job", sa.Column("locked_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("agent_job", "locked_at")
    op.drop_column("agent_job", "locked_by")
