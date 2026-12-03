from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

from app.infrastructure.db.models import Base

BASELINE = "0001_baseline"


def _config(url: str) -> Config:
    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", url)
    return config


def _table_names(url: str) -> set[str]:
    engine = sa.create_engine(url)
    try:
        return set(sa.inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_empty_database_upgrade_and_downgrade(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    config = _config(url)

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


def test_legacy_database_can_be_stamped_and_upgraded(tmp_path: Path) -> None:
    """模拟重构前的老库：有表、无 alembic_version、已有数据。"""
    path = tmp_path / "legacy.db"
    url = f"sqlite:///{path}"

    engine = sa.create_engine(url)
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "INSERT INTO user (public_id, display_name, status, created_at) "
                "VALUES ('LEGACY01', '老玩家', 'active', CURRENT_TIMESTAMP)"
            )
        )
    engine.dispose()

    config = _config(url)
    command.stamp(config, BASELINE)
    command.upgrade(config, "head")

    engine = sa.create_engine(url)
    try:
        with engine.connect() as connection:
            version = connection.execute(
                sa.text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            name = connection.execute(
                sa.text("SELECT display_name FROM user WHERE public_id='LEGACY01'")
            ).scalar_one()
    finally:
        engine.dispose()

    assert version == BASELINE
    assert name == "老玩家"
