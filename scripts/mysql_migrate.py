"""对 MySQL 四个项目库执行 Alembic 迁移。

用法：
    python scripts/mysql_migrate.py
    python scripts/mysql_migrate.py --database coc

要求：
- `.env` 配置 `TRPG_MYSQL_BASE=mysql+pymysql://user:pass@host:3306`
- 账号对 trpg_portal / trpg_coc / trpg_dnd / trpg_custom 有 DDL/DML 权限
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import create_engine, text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402

DATABASES = ("portal", "coc", "dnd", "custom")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MySQL 项目库迁移")
    parser.add_argument(
        "--database",
        action="append",
        choices=DATABASES,
        help="只迁移指定库；默认为四个全部",
    )
    return parser.parse_args()


def _database_url(base: str, name: str) -> str:
    parts = urlsplit(base)
    query = dict(parse_qsl(parts.query))
    query.setdefault("charset", settings.trpg_mysql_charset)
    database = f"{settings.trpg_mysql_db_prefix}{name}"
    return urlunsplit(
        (parts.scheme, parts.netloc, f"/{database}", urlencode(query), parts.fragment)
    )


def _ensure_version_table(url: str) -> None:
    """Alembic 默认版本表 VARCHAR(32) 装不下长 revision id。"""
    charset = settings.trpg_mysql_charset
    engine = create_engine(url, future=True)
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE IF NOT EXISTS alembic_version ("
                "version_num VARCHAR(255) NOT NULL, "
                "CONSTRAINT alembic_version_pkc PRIMARY KEY (version_num)"
                f") ENGINE=InnoDB DEFAULT CHARSET={charset}"
            )
        )


def main() -> int:
    args = parse_args()
    base = (settings.trpg_mysql_base or "").strip()
    if not base:
        print("未配置 TRPG_MYSQL_BASE；请先写入 .env。")
        return 2
    targets = args.database or list(DATABASES)
    for name in targets:
        url = _database_url(base, name)
        _ensure_version_table(url)
        env = os.environ.copy()
        env["DATABASE_URL"] = url
        env.pop("APP_MODE", None)
        env.pop("MODE_DATABASE_URL", None)
        print(f"[mysql] migrate {settings.trpg_mysql_db_prefix}{name}")
        result = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env=env,
        )
        if result.returncode != 0:
            return result.returncode
    print("[mysql] all migrations done")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
