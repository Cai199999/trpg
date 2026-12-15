"""统一入口：一个账号，代理到 coc/dnd/custom 三个模式服务。

用法：
    python scripts/run_portal.py --port 8900

三个模式服务分别用：
    python scripts/run_house.py --mode coc --port 8901
    python scripts/run_house.py --mode dnd --port 8902
    python scripts/run_house.py --mode custom --port 8903
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="TRPG 统一入口")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8900)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    uvicorn.run(
        "app.portal:create_portal_app",
        factory=True,
        host=args.host,
        port=args.port,
        log_level="info",
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
