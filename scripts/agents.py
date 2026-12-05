"""智能体登记表命令行：查看、校验、生成 Markdown。

用法：
    python scripts/agents.py             # 表格
    python scripts/agents.py --markdown  # Markdown 表格
    python scripts/agents.py --json      # JSON
    python scripts/agents.py --check     # CI 自检，失败退出 1
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.agent_registry import (  # noqa: E402
    markdown_table,
    registry_payload,
    validate_registry,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="智能体登记表")
    parser.add_argument("--markdown", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    issues = validate_registry()
    if args.check:
        if issues:
            for issue in issues:
                print(f"[agents] FAIL {issue}")
            return 1
        print(f"[agents] PASS：{len(registry_payload()['items'])} 个 Agent 已登记")
        return 0
    if args.json:
        print(json.dumps(registry_payload(), ensure_ascii=False, indent=2))
        return 0
    if args.markdown:
        print(markdown_table())
        return 0
    payload = registry_payload()
    print(f"{'ID':<18} {'类型':<13} {'状态':<10} {'模型':<16} 名称")
    for item in payload["items"]:
        print(
            f"{item['id']:<18} {item['kind']:<13} {item['status']:<10} "
            f"{str(item.get('model') or '—'):<16} {item['name']}"
        )
    if issues:
        print("\n自检问题：")
        for issue in issues:
            print(f"- {issue}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
