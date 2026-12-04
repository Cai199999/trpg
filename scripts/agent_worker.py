"""独立 Agent worker：处理 agent_job outbox 中的暗线任务。

用法：
    python scripts/agent_worker.py
"""

from __future__ import annotations

from app.application.agent_job_service import AgentJobWorker
from app.infrastructure.db.session import init_db


def main() -> None:
    init_db()
    worker = AgentJobWorker()
    print("[agent-worker] started")
    try:
        worker.run_forever()
    except KeyboardInterrupt:
        print("[agent-worker] stopped")


if __name__ == "__main__":
    main()
