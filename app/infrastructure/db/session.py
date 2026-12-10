from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import resolve_database_url, settings

DATABASE_URL = resolve_database_url()

_engine_kwargs: dict = {"echo": settings.db_echo}
if DATABASE_URL.startswith("sqlite"):
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
    if ":///" in DATABASE_URL:
        db_path = DATABASE_URL.split(":///", 1)[1]
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
else:
    # MySQL 等网络数据库：避免连接失效与连接数无限增长。
    _engine_kwargs.update(
        pool_pre_ping=settings.db_pool_pre_ping,
        pool_recycle=settings.db_pool_recycle,
        pool_size=settings.db_pool_size,
        max_overflow=settings.db_max_overflow,
    )

engine = create_engine(DATABASE_URL, future=True, **_engine_kwargs)
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)

# 与 migrations/versions/0001_baseline.py 对应；旧库无版本表时先 stamp 到这里。
BASELINE_REVISION = "0001_baseline"


def _alembic_config() -> Config:
    root = Path(__file__).resolve().parents[3]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    config.set_main_option("sqlalchemy.url", DATABASE_URL)
    return config


def _ensure_version_table() -> None:
    """MySQL 的 alembic_version 默认 VARCHAR(32)，装不下长 revision id。

    在空库首次升级前先建一张 VARCHAR(255) 的版本表，Alembic 会直接复用；
    SQLite 不受长度限制，保持原行为。
    """
    if engine.dialect.name != "mysql":
        return
    charset = settings.trpg_mysql_charset
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS alembic_version ("
                "version_num VARCHAR(255) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)"
                f") ENGINE=InnoDB DEFAULT CHARSET={charset}"
            )
        )


def init_db() -> None:
    """把数据库升级到最新 Alembic 版本。

    1. 空库：直接 upgrade head；
    2. 已有表但没有 alembic_version（重构前的老库）：先 stamp 基线再升级；
    3. 已有版本：upgrade head（幂等）。
    """
    _ensure_version_table()
    tables = set(inspect(engine).get_table_names())
    config = _alembic_config()
    if tables and "alembic_version" not in tables:
        command.stamp(config, BASELINE_REVISION)
    command.upgrade(config, "head")


@contextmanager
def db_session():
    """一个用例一个事务；异常回滚，正常提交。"""
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
