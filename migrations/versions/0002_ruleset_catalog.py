"""ruleset catalog: 规则系统与版本目录

Revision ID: 0002_ruleset_catalog
Revises: 0001_baseline
Create Date: 2026-12-03
"""

from datetime import datetime, timezone
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002_ruleset_catalog"
down_revision: Union[str, None] = "0001_baseline"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BigIntPK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


CUSTOM_LICENSE = {
    "spdx": "LicenseRef-Original",
    "name": "trpg-agent 自研规则",
    "attribution": "trpg-agent 原创规则与内容。",
}

COC_LICENSE = {
    "spdx": "LicenseRef-Original",
    "name": "原创内容（非官方兼容）",
    "attribution": "本规则只实现机制与原创表述，不含 Chaosium 官方规则书文本。",
    "compatibility_notice": "非官方兼容作品，与 Chaosium 无关联。",
}

DND_LICENSE = {
    "spdx": "CC-BY-4.0",
    "name": "Creative Commons Attribution 4.0",
    "url": "https://creativecommons.org/licenses/by/4.0/",
    "attribution": (
        "This work includes material taken from the System Reference Document "
        "5.1 by Wizards of the Coast LLC, available under CC BY 4.0."
    ),
}

RULESETS = [
    {
        "id": "coc7e",
        "name": "CoC 7e 核心",
        "family": "coc",
        "status": "active",
        "description": "宇宙恐怖 d100 核心：技能、理智、战斗。非官方兼容。",
    },
    {
        "id": "dnd5e_srd",
        "name": "D&D 5e SRD 5.1",
        "family": "dnd",
        "status": "active",
        "description": "d20 奇幻子集：检定、豁免、战斗、法术位。CC BY 4.0。",
    },
    {
        "id": "custom_d100",
        "name": "自定义 d100",
        "family": "custom",
        "status": "active",
        "description": "自研 d100 规则，支持旧版/新版并存。",
    },
    {
        "id": "d100_core",
        "name": "旧版 d100 内核",
        "family": "custom",
        "status": "deprecated",
        "description": "重构前的 d100 规则标识，仅用于旧数据回放。",
    },
]

VERSIONS = [
    {
        "ruleset_id": "coc7e",
        "version": "1.0",
        "engine_key": "coc7e_v1",
        "character_schema_version": "1.0",
        "status": "active",
        "is_default": True,
        "capabilities_json": ["skills", "sanity", "combat", "opposed"],
        "license_json": COC_LICENSE,
    },
    {
        "ruleset_id": "dnd5e_srd",
        "version": "5.1",
        "engine_key": "dnd5e_srd_v1",
        "character_schema_version": "1.0",
        "status": "active",
        "is_default": True,
        "capabilities_json": ["abilities", "saves", "combat", "spells", "rest"],
        "license_json": DND_LICENSE,
    },
    {
        "ruleset_id": "custom_d100",
        "version": "2.0",
        "engine_key": "custom_d100_v2",
        "character_schema_version": "2.0",
        "status": "active",
        "is_default": True,
        "capabilities_json": ["skills", "resources", "versioned"],
        "license_json": CUSTOM_LICENSE,
    },
    {
        "ruleset_id": "custom_d100",
        "version": "1.0",
        "engine_key": "custom_d100_v1",
        "character_schema_version": "0.1",
        "status": "legacy_selectable",
        "is_default": False,
        "capabilities_json": ["skills", "resources"],
        "license_json": CUSTOM_LICENSE,
    },
    {
        "ruleset_id": "d100_core",
        "version": "0.1.0",
        "engine_key": "custom_d100_v1",
        "character_schema_version": "0.1",
        "status": "alias",
        "is_default": False,
        "capabilities_json": ["skills", "resources"],
        "license_json": CUSTOM_LICENSE,
    },
]


def upgrade() -> None:
    op.create_table(
        "ruleset",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("family", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_ruleset_family", "ruleset", ["family"])

    op.create_table(
        "ruleset_version",
        sa.Column("id", BigIntPK, primary_key=True, autoincrement=True),
        sa.Column(
            "ruleset_id", sa.String(32), sa.ForeignKey("ruleset.id"), nullable=False
        ),
        sa.Column("version", sa.String(16), nullable=False),
        sa.Column("engine_key", sa.String(64), nullable=False),
        sa.Column("character_schema_version", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("capabilities_json", sa.JSON(), nullable=False),
        sa.Column("license_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("ruleset_id", "version", name="uq_ruleset_version"),
    )
    op.create_index("ix_ruleset_version_ruleset_id", "ruleset_version", ["ruleset_id"])
    op.create_index(
        "ix_ruleset_version_default",
        "ruleset_version",
        ["ruleset_id", "status", "is_default"],
    )

    now = datetime.now(timezone.utc)
    ruleset_table = sa.table(
        "ruleset",
        sa.column("id", sa.String),
        sa.column("name", sa.String),
        sa.column("family", sa.String),
        sa.column("status", sa.String),
        sa.column("description", sa.Text),
        sa.column("created_at", sa.DateTime),
    )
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
        ruleset_table,
        [{**row, "created_at": now} for row in RULESETS],
    )
    op.bulk_insert(
        version_table,
        [{**row, "created_at": now} for row in VERSIONS],
    )


def downgrade() -> None:
    op.drop_index("ix_ruleset_version_default", table_name="ruleset_version")
    op.drop_index("ix_ruleset_version_ruleset_id", table_name="ruleset_version")
    op.drop_table("ruleset_version")
    op.drop_index("ix_ruleset_family", table_name="ruleset")
    op.drop_table("ruleset")
