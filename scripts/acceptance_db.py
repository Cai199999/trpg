"""验收/基准脚本数据库准备：统一使用 MySQL 测试库，禁止回退 SQLite。"""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read_env_file_value(name: str) -> str:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() == name:
            return value.strip().strip('"').strip("'")
    return ""


def mysql_test_url() -> str:
    url = os.environ.get("MYSQL_TEST_URL") or _read_env_file_value("MYSQL_TEST_URL")
    if not str(url or "").startswith("mysql"):
        raise RuntimeError(
            "验收脚本必须配置 MYSQL_TEST_URL 指向 MySQL 测试库（禁止使用 SQLite）"
        )
    return str(url)


def configure_mysql_env(*, mode: str = "") -> str:
    """在导入 app 模块前设置数据库环境变量。"""
    url = mysql_test_url()
    os.environ["MYSQL_TEST_URL"] = url
    if mode:
        os.environ["APP_MODE"] = mode
        os.environ["MODE_DATABASE_URL"] = url
    else:
        os.environ.pop("APP_MODE", None)
        os.environ.pop("MODE_DATABASE_URL", None)
        os.environ["DATABASE_URL"] = url
    return url


def reset_mysql_schema() -> None:
    """清空并重建 MySQL 测试库结构（仅允许对 MYSQL_TEST_URL 指向的测试库执行）。"""
    from sqlalchemy import MetaData, Table, create_engine

    from app.config import settings
    from app.infrastructure.db.models import Base
    from app.infrastructure.db.session import engine as app_engine, init_db

    url = mysql_test_url()
    if str(settings.mysql_test_url) != url:
        raise RuntimeError("数据库配置不一致：请先 configure_mysql_env 再重置结构")
    if "trpg_test" not in url:
        raise RuntimeError("验收脚本只允许重置 trpg_test 专用测试库")
    reset_engine = create_engine(url, future=True)
    Base.metadata.drop_all(reset_engine)
    Table("alembic_version", MetaData()).drop(reset_engine, checkfirst=True)
    reset_engine.dispose()
    app_engine.dispose()
    init_db()
    app_engine.dispose()


def runtime_mysql_url() -> str:
    """只读分析脚本使用的 MySQL 连接串：优先 DATABASE_URL，其次 MYSQL_TEST_URL。"""
    url = (
        os.environ.get("DATABASE_URL")
        or _read_env_file_value("DATABASE_URL")
        or mysql_test_url()
    )
    if not str(url or "").startswith("mysql"):
        raise RuntimeError("只读分析脚本必须连接 MySQL，禁止使用 SQLite")
    return str(url)
