"""查看角色 Agent 最近对话 trace。

用法：
    .venv/bin/python scripts/character_agent_trace.py list --profile 1 --limit 5
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.character_agent_service import CharacterAgentService  # noqa: E402
from app.infrastructure.db.session import init_db  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="角色 Agent trace")
    sub = parser.add_subparsers(dest="command", required=True)
    list_cmd = sub.add_parser("list")
    list_cmd.add_argument("--profile", type=int, required=True)
    list_cmd.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()

    init_db()
    service = CharacterAgentService()
    if args.command == "list":
        print(
            json.dumps(
                service.list_traces(args.profile, args.limit),
                ensure_ascii=False,
                indent=2,
            )
        )


if __name__ == "__main__":
    main()
