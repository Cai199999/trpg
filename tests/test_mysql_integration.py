"""MySQL 8 集成测试：默认跳过，配置 MYSQL_TEST_URL 后运行。

只使用专用测试库；测试开始前清空并重新迁移，不会碰 portal/coc/dnd/custom。
"""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.infrastructure.db.models import (
    Base,
    Event,
    Profile,
    Room,
    RoomMember,
    User,
)

pytestmark = pytest.mark.skipif(
    not settings.mysql_test_url,
    reason="未配置 MYSQL_TEST_URL，跳过 MySQL 集成测试",
)


@pytest.fixture(scope="module")
def engine():
    engine = create_engine(settings.mysql_test_url, future=True)
    Base.metadata.drop_all(engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
        connection.execute(
            text(
                "CREATE TABLE alembic_version ("
                "version_num VARCHAR(255) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)"
                f") ENGINE=InnoDB DEFAULT CHARSET={settings.trpg_mysql_charset}"
            )
        )
    config = Config("alembic.ini")
    config.set_main_option("script_location", "migrations")
    config.set_main_option("sqlalchemy.url", settings.mysql_test_url)
    command.upgrade(config, "head")
    yield engine
    engine.dispose()


def test_migrations_create_schema_without_physical_foreign_keys(engine) -> None:
    with engine.connect() as connection:
        tables = connection.execute(
            text(
                "select count(*) from information_schema.tables "
                "where table_schema = database()"
            )
        ).scalar()
        fks = connection.execute(
            text(
                "select count(*) from information_schema.table_constraints "
                "where table_schema = database() and constraint_type = 'FOREIGN KEY'"
            )
        ).scalar()
        version_length = connection.execute(
            text(
                "select character_maximum_length from information_schema.columns "
                "where table_schema = database() "
                "and table_name = 'alembic_version' "
                "and column_name = 'version_num'"
            )
        ).scalar()
    assert tables >= 20
    assert fks == 0
    assert version_length >= 64


def test_repository_models_round_trip_json_and_unique(engine) -> None:
    with Session(engine) as session:
        user = User(public_id="MYSQLTEST01", display_name="MySQL 测试")
        session.add(user)
        session.flush()
        profile = Profile(
            user_id=user.id,
            slot="coc",
            family="coc",
            display_name="测试档案",
        )
        session.add(profile)
        session.flush()
        room = Room(
            code="MYQ1",
            title="MySQL 集成房",
            host_id=user.id,
            host_profile_id=profile.id,
            ruleset_id="coc7e",
            ruleset_version="1.0",
            character_schema_version="1.0",
            content_pack_id="core_coc7e",
            content_pack_version="1.0.0",
            module_id="the_sleepless_castle",
            run_sheet_json={"id": "test"},
            state_json={"current_node_id": "kn_01", "clues": ["clue_01"]},
        )
        session.add(room)
        session.flush()
        session.add(
            RoomMember(
                room_id=room.id,
                user_id=user.id,
                profile_id=profile.id,
                role="player",
                seat_no=1,
            )
        )
        session.add(
            Event(
                room_id=room.id,
                seq=1,
                type="room.created",
                schema_version=1,
                channel="system",
                visibility="table",
                author_type="system",
                payload_json={"hello": "世界"},
            )
        )
        session.commit()

        loaded = session.get(Room, room.id)
        assert loaded is not None
        assert loaded.state_json["clues"] == ["clue_01"]
        event = session.query(Event).filter_by(room_id=room.id).one()
        assert event.payload_json["hello"] == "世界"

        duplicate = Profile(
            user_id=user.id,
            slot="coc",
            family="coc",
            display_name="重复档案",
        )
        session.add(duplicate)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()
