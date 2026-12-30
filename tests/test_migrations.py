"""Alembic 迁移链回归：统一在 MySQL 测试库（trpg_test）上执行。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

BASELINE = "0001_baseline"


def _mysql_url() -> str:
    url = os.environ.get("MYSQL_TEST_URL") or ""
    if not url.startswith("mysql"):
        raise RuntimeError("迁移测试必须配置 MYSQL_TEST_URL（不允许 SQLite）")
    return url


def _config(url: str) -> Config:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def _head_revision() -> str:
    head = ScriptDirectory.from_config(_config(_mysql_url())).get_current_head()
    assert head
    return head


def _table_names(url: str) -> set[str]:
    engine = sa.create_engine(url)
    try:
        return set(sa.inspect(engine).get_table_names())
    finally:
        engine.dispose()


def _drop_all_tables(url: str) -> None:
    from app.infrastructure.db.models import Base

    engine = sa.create_engine(url)
    try:
        Base.metadata.drop_all(engine)
        sa.Table("alembic_version", sa.MetaData()).drop(engine, checkfirst=True)
    finally:
        engine.dispose()


@pytest.fixture(autouse=True)
def _restore_mysql_head_after_migration_test():
    yield
    url = _mysql_url()
    _drop_all_tables(url)
    command.upgrade(_config(url), "head")


def test_empty_database_upgrade_and_downgrade() -> None:
    url = _mysql_url()
    config = _config(url)
    _drop_all_tables(url)

    command.upgrade(config, "head")
    tables = _table_names(url)
    assert {
        "user",
        "room",
        "room_member",
        "character",
        "room_character",
        "event",
        "scene",
        "ruleset",
        "ruleset_version",
        "profile",
        "user_preference",
        "character_revision",
        "session_archive",
        "interaction_event",
        "feedback",
        "turn_snapshot",
    } <= tables
    assert "alembic_version" in tables

    command.downgrade(config, "base")
    tables = _table_names(url)
    assert "user" not in tables
    # Alembic 会保留空的版本表，但不应再有版本行。
    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).all()
    finally:
        engine.dispose()
    assert rows == []

    command.upgrade(config, "head")
    assert "event" in _table_names(url)


def test_legacy_database_is_backfilled_without_data_loss() -> None:
    """模拟重构前的老库：7 张表、无 alembic_version、已有完整对局数据。"""
    url = _mysql_url()
    config = _config(url)
    _drop_all_tables(url)

    # 先建出重构前的基线 schema。
    command.upgrade(config, BASELINE)

    run_sheet = {
        "id": "lighthouse_30",
        "ruleset": {
            "id": "d100_core",
            "version": "0.1.0",
            "character_schema_version": "0.1",
        },
    }
    sheet = {"name": "记者", "hp": 12, "sanity": 55}
    scene_json = {"id": "lighthouse", "zones": [], "tokens": []}

    engine = sa.create_engine(url)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO user (id, public_id, display_name, status, created_at) "
                "VALUES (1, 'LEGACY01', '老玩家', 'active', CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO `character` "
                "(id, owner_id, ruleset_id, schema_version, name, sheet_json, "
                " status, created_at) "
                "VALUES (1, 1, 'd100_core', '0.1', '记者', :sheet, 'active', "
                "CURRENT_TIMESTAMP)"
            ),
            {"sheet": json.dumps(sheet, ensure_ascii=False)},
        )
        connection.execute(
            sa.text(
                "INSERT INTO room "
                "(id, code, title, host_id, status, dm_mode, difficulty, ruleset_id, "
                " min_players, recommended_players, max_players, time_target_min, "
                " run_sheet_json, state_json, last_event_seq, created_at) "
                "VALUES (1, 'ABC123', '灯塔最后一夜', 1, 'playing', 0, 'standard', "
                "'d100_core', 1, 1, 4, 30, :run_sheet, '{}', 1, CURRENT_TIMESTAMP)"
            ),
            {"run_sheet": json.dumps(run_sheet, ensure_ascii=False)},
        )
        connection.execute(
            sa.text(
                "INSERT INTO room_member "
                "(id, room_id, user_id, role, is_ai, seat_no, ready, status, joined_at) "
                "VALUES (1, 1, 1, 'host', 0, 1, 1, 'joined', CURRENT_TIMESTAMP)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO room_character "
                "(id, room_id, member_id, character_id, snapshot_json, "
                " approval_status, created_at) "
                "VALUES (1, 1, 1, 1, :snapshot, 'approved', CURRENT_TIMESTAMP)"
            ),
            {"snapshot": json.dumps(sheet, ensure_ascii=False)},
        )
        connection.execute(
            sa.text(
                "INSERT INTO scene "
                "(id, room_id, name, map_mode, scene_json, version, created_at) "
                "VALUES (1, 1, '灯塔', 'zone', :scene, 1, CURRENT_TIMESTAMP)"
            ),
            {"scene": json.dumps(scene_json, ensure_ascii=False)},
        )
        connection.execute(
            sa.text(
                "INSERT INTO event "
                "(id, room_id, seq, type, schema_version, channel, visibility, "
                " author_type, canon, payload_json, created_at) "
                "VALUES (1, 1, 1, 'room.created', 1, 'system', 'table', 'system', "
                " 1, '{}', CURRENT_TIMESTAMP)"
            )
        )
    sa.Table("alembic_version", sa.MetaData()).drop(engine, checkfirst=True)
    engine.dispose()

    command.stamp(config, BASELINE)
    command.upgrade(config, "head")

    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            user_name = connection.execute(
                sa.text("SELECT display_name FROM user WHERE id=1")
            ).scalar_one()
            profile_count = connection.execute(
                sa.text("SELECT count(*) FROM profile WHERE user_id=1")
            ).scalar_one()
            character_profile = connection.execute(
                sa.text("SELECT profile_id FROM `character` WHERE id=1")
            ).scalar_one()
            room_pin = connection.execute(
                sa.text(
                    "SELECT ruleset_version, content_pack_id, module_id "
                    "FROM room WHERE id=1"
                )
            ).one()
            state_json = connection.execute(
                sa.text("SELECT state_json FROM room_character WHERE id=1")
            ).scalar_one()
            event_ruleset = connection.execute(
                sa.text("SELECT ruleset_id FROM event WHERE id=1")
            ).scalar_one()
            orphan_characters = connection.execute(
                sa.text(
                    "SELECT count(*) FROM `character` c "
                    "LEFT JOIN profile p ON c.profile_id = p.id "
                    "WHERE c.profile_id IS NOT NULL AND p.id IS NULL"
                )
            ).scalar_one()
    finally:
        engine.dispose()

    assert version == _head_revision()
    assert user_name == "老玩家"
    assert profile_count == 3
    assert character_profile is not None
    assert tuple(room_pin) == ("0.1.0", "custom_lighthouse", "lighthouse_30")
    assert json.loads(state_json) == sheet
    assert event_ruleset is None
    assert orphan_characters == 0


def test_item_source_type_column_holds_inventory_source() -> None:
    """character_inventory 等来源值不能超过 MySQL 列宽。"""
    url = _mysql_url()
    command.upgrade(_config(url), "head")
    engine = sa.create_engine(url)
    try:
        column = next(
            item
            for item in sa.inspect(engine).get_columns("item_instance")
            if item["name"] == "source_type"
        )
        assert column["type"].length >= len("character_inventory")
    finally:
        engine.dispose()
