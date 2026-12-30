"""启动单个模式房子：独立 APP_MODE 与 MySQL 模式库。

用法：
    python scripts/run_house.py --mode coc --port 8901
    python scripts/run_house.py --mode dnd --port 8902
    python scripts/run_house.py --mode custom --port 8903
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TRPG 单模式服务")
    parser.add_argument("--mode", required=True, choices=["coc", "dnd", "custom"])
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    os.environ["APP_MODE"] = args.mode
    if not os.environ.get("MODE_DATABASE_URL"):
        from app.config import resolve_database_url

        os.environ["MODE_DATABASE_URL"] = resolve_database_url()
    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        log_level="info",
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
