"""custom declarative declarative ruleset version 3.0

Revision ID: 0047_custom_declarative_ruleset
Revises: 0046_llmops_automation
Create Date: 2026-12-31
"""

from datetime import datetime, timezone
from typing import Union

import sqlalchemy as sa
from alembic import op

revision: str = "0047_custom_declarative_ruleset"
down_revision: Union[str, None] = "0046_llmops_automation"
branch_labels: Union[str, tuple[str, ...], None] = None
depends_on: Union[str, tuple[str, ...], None] = None

CUSTOM_LICENSE = {
    "spdx": "LicenseRef-Original",
    "name": "trpg-agent 自研规则",
    "attribution": "trpg-agent 原创规则与内容。",
}


def upgrade() -> None:
    version_table = sa.table(
        "ruleset_version",
        sa.column("ruleset_id", sa.String),
        sa.column("version", sa.String),
        sa.column("engine_key", sa.String),
        sa.column("character_schema_version", sa.String),
        sa.column("status", sa.String),
        sa.column("is_default", sa.Boolean),
        sa.column("capabilities_json", sa.JSON),
        sa.column("license_json", sa.JSON),
        sa.column("created_at", sa.DateTime),
    )
    op.bulk_insert(
        version_table,
        [
            {
                "ruleset_id": "custom_d100",
                "version": "3.0",
                "engine_key": "custom_d100_declarative",
                "character_schema_version": "3.0",
                "status": "active",
                "is_default": False,
                "capabilities_json": [
                    "skills",
                    "resources",
                    "declarative",
                ],
                "license_json": CUSTOM_LICENSE,
                "created_at": datetime.now(timezone.utc),
            }
        ],
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "DELETE FROM ruleset_version "
            "WHERE ruleset_id = 'custom_d100' AND version = '3.0'"
        )
    )
