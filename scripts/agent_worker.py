"""独立 Agent worker：处理 agent_job outbox 中的暗线任务。

用法：
    python scripts/agent_worker.py
    python scripts/agent_worker.py --ruleset-mode coc
    python scripts/agent_worker.py --ruleset-mode dnd
    python scripts/agent_worker.py --ruleset-mode custom
"""

from __future__ import annotations

import argparse

from app.application.agent_job_service import AgentJobWorker
from app.infrastructure.db.session import init_db


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Agent 暗线任务 worker")
    parser.add_argument(
        "--ruleset-mode",
        default=None,
        choices=["coc", "dnd", "custom"],
        help="只处理指定规则模式的房间任务；不传则处理全部",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    init_db()
    worker = AgentJobWorker(ruleset_mode=args.ruleset_mode)
    print(f"[agent-worker] started mode={worker.ruleset_mode or 'all'}")
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        print("[agent-worker] stopped")


if __name__ == "__main__":
    main()
