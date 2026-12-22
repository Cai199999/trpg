#!/usr/bin/env python3
"""道具 Agent 真实模型输出报告（golden 集 + 空名称/空描述补测）。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUTPUT = ROOT / "data" / "golden" / "eval" / "item_agent_outputs_20261222.json"


def main() -> int:
    from app.application.a2a_eval_service import A2AEvalService, load_cases
    from app.application.item_agent_service import ItemAgentService
    from app.config import settings

    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        print("必须使用真实模型且配置 DEEPSEEK_API_KEY")
        return 2
    cases = load_cases(str(ROOT / "data" / "a2a" / "golden" / "cases.json"))
    captured: list[dict] = []

    def executor(case):
        response = ItemAgentService().create(case.input, seed=case.seed)
        captured.append({"id": case.id, "input": case.input, "response": response})
        return response

    golden_report = A2AEvalService().run(cases, executor)
    extras = []
    for extra_id, payload in (
        (
            "session_item_with_uses",
            {
                "scene": "钟楼地下室",
                "item_type": "session_item",
                "uses": 2,
                "name": "",
                "description": "",
            },
        ),
        (
            "key_item_bound_node",
            {
                "scene": "灯塔控制台",
                "item_type": "key_item",
                "node_id": "kn_03",
                "name": "",
                "description": "",
            },
        ),
        (
            "session_item_warehouse_scene",
            {
                "scene": "旧码头仓库",
                "item_type": "session_item",
                "uses": 1,
                "name": "",
                "description": "",
            },
        ),
    ):
        extras.append(
            {
                "id": extra_id,
                "input": payload,
                "response": ItemAgentService().create(payload, seed=7),
            }
        )
    report = {
        "model": settings.item_agent_model or settings.deepseek_model,
        "provider": settings.llm_provider,
        "golden": {
            "total": golden_report["total"],
            "passed": golden_report["passed"],
            "pass_rate": golden_report["pass_rate"],
            "failures": golden_report["failures"],
        },
        "cases": captured,
        "extras": extras,
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"report: {OUTPUT}")
    return 0 if golden_report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
