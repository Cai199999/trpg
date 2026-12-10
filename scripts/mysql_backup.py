"""MySQL 四库备份/恢复。

用法：
    python scripts/mysql_backup.py --backup
    python scripts/mysql_backup.py --restore data/backup/20261210-120000 \
        --database test --yes

- 备份使用 `mysqldump --single-transaction`，输出 gzip + manifest；
- 恢复使用 `mysql` 客户端，只允许恢复到显式指定库；
- 账号/密码通过临时 0600 defaults-extra-file 传入，不进入命令行；
- 默认备份目录 `data/backup/<timestamp>`。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import settings  # noqa: E402

MODES = ("portal", "coc", "dnd", "custom")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="MySQL 备份/恢复")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--backup", action="store_true")
    action.add_argument("--restore", metavar="DIR")
    parser.add_argument(
        "--database", default="", help="恢复目标：portal/coc/dnd/custom/test"
    )
    parser.add_argument(
        "--source",
        default="",
        help="备份中的源库名；默认与 --database 相同，可用于恢复演练",
    )
    parser.add_argument(
        "--out", default="", help="备份目录；默认 data/backup/<timestamp>"
    )
    parser.add_argument("--yes", action="store_true", help="确认恢复")
    return parser.parse_args()


def _defaults_file() -> str:
    base = (settings.trpg_mysql_base or "").strip()
    if not base:
        raise SystemExit("未配置 TRPG_MYSQL_BASE")
    parts = urlsplit(base)
    password = parts.password or ""

    def quote(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'

    lines = [
        "[client]",
        f"host={parts.hostname or '127.0.0.1'}",
        f"port={parts.port or 3306}",
        f"user={parts.username or ''}",
        f"password={quote(password)}",
        f"default-character-set={settings.trpg_mysql_charset}",
    ]
    handle = tempfile.NamedTemporaryFile(
        "w", prefix="trpg-mysql-", suffix=".cnf", delete=False, encoding="utf-8"
    )
    handle.write("\n".join(lines) + "\n")
    handle.close()
    os.chmod(handle.name, stat.S_IRUSR | stat.S_IWUSR)
    return handle.name


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup() -> int:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = Path(args.out) if args.out else ROOT / "data" / "backup" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    defaults = _defaults_file()
    manifest = {"created_at": stamp, "items": []}
    try:
        for mode in MODES:
            database = f"{settings.trpg_mysql_db_prefix}{mode}"
            target = out_dir / f"{database}.sql.gz"
            command = [
                "mysqldump",
                f"--defaults-extra-file={defaults}",
                "--single-transaction",
                "--routines",
                "--triggers",
                "--set-gtid-purged=OFF",
                database,
            ]
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            assert process.stdout is not None
            with gzip.open(target, "wb") as output:
                for chunk in iter(lambda: process.stdout.read(1024 * 1024), b""):
                    output.write(chunk)
            stderr = process.stderr.read() if process.stderr else b""
            if process.wait() != 0:
                print(stderr.decode("utf-8", errors="ignore"))
                return process.returncode or 1
            manifest["items"].append(
                {
                    "database": database,
                    "file": target.name,
                    "bytes": target.stat().st_size,
                    "sha256": _sha256(target),
                }
            )
            print(f"[backup] {database} -> {target}")
    finally:
        Path(defaults).unlink(missing_ok=True)
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[backup] manifest -> {out_dir / 'manifest.json'}")
    return 0


def restore(directory: str, database: str) -> int:
    if not args.yes:
        print("恢复会覆盖目标库中的同名表；确认后加 --yes。")
        return 2
    if not database:
        print("必须指定 --database（portal/coc/dnd/custom/test）。")
        return 2
    root = Path(directory)
    manifest_path = root / "manifest.json"
    if not manifest_path.exists():
        print(f"缺少 manifest：{manifest_path}")
        return 2
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    source_key = args.source or database
    source_name = f"{settings.trpg_mysql_db_prefix}{source_key}"
    target_name = f"{settings.trpg_mysql_db_prefix}{database}"
    item = next(
        (
            row
            for row in manifest.get("items") or []
            if row.get("database") == source_name
            or row.get("file", "").startswith(source_name + ".")
        ),
        None,
    )
    if item is None:
        print(f"备份中没有目标库：{source_name}")
        return 2
    source = root / item["file"]
    if _sha256(source) != item.get("sha256"):
        print("备份文件校验失败（sha256 不匹配）。")
        return 2
    defaults = _defaults_file()
    try:
        process = subprocess.Popen(
            [
                "mysql",
                f"--defaults-extra-file={defaults}",
                target_name,
            ],
            stdin=subprocess.PIPE,
        )
        assert process.stdin is not None
        with gzip.open(source, "rb") as input_file:
            for chunk in iter(lambda: input_file.read(1024 * 1024), b""):
                process.stdin.write(chunk)
        process.stdin.close()
        returncode = process.wait()
    finally:
        Path(defaults).unlink(missing_ok=True)
    if returncode != 0:
        print(f"[restore] 失败：{returncode}")
        return returncode
    print(f"[restore] {source} -> {target_name}")
    return 0


args = parse_args()

if __name__ == "__main__":
    if args.backup:
        raise SystemExit(backup())
    raise SystemExit(restore(args.restore, args.database))
