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
    query.setdefault("charset", "utf8mb4")
    return urlunsplit(
        (parts.scheme, parts.netloc, f"/trpg_{name}", urlencode(query), parts.fragment)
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
        env = os.environ.copy()
        env["DATABASE_URL"] = url
        env.pop("APP_MODE", None)
        env.pop("MODE_DATABASE_URL", None)
        print(f"[mysql] migrate trpg_{name}")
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
