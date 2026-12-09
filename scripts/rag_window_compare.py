"""比较 recent=12 与 recent=8 的飞轮指标，辅助 P3 决策。

用法：
    .venv/bin/python scripts/rag_window_compare.py \
        data/golden/rag/recent12.json data/golden/rag/recent8.json
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

METRICS = (
    "completion_rate",
    "ending_rate",
    "required_fact_recall_avg",
    "rag_used_rate",
    "total_tokens",
    "llm_latency_ms_avg",
    "core_clue_acquisition_rate",
    "conclusion_formation_rate",
    "evidence_independence_rate",
    "reasoning_hit_rate",
    "contradictions",
    "errors",
    "llm_errors",
    "llm_fallbacks",
)


def load_summary(path: str) -> dict:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return dict(payload.get("summary") or {}), payload


def fmt(value: object) -> str:
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def main() -> int:
    parser = argparse.ArgumentParser(description="RAG 窗口对比")
    parser.add_argument("recent12")
    parser.add_argument("recent8")
    args = parser.parse_args()
    twelve, twelve_payload = load_summary(args.recent12)
    eight, eight_payload = load_summary(args.recent8)

    print("| 指标 | recent=12 | recent=8 | 变化 |")
    print("| --- | ---: | ---: | ---: |")
    for key in METRICS:
        a = twelve.get(key, 0)
        b = eight.get(key, 0)
        delta = ""
        if isinstance(a, (int, float)) and isinstance(b, (int, float)):
            delta = f"{b - a:+.3f}" if isinstance(a, float) or isinstance(b, float) else f"{b - a:+d}"
        print(f"| {key} | {fmt(a)} | {fmt(b)} | {delta} |")

    completion_ok = float(eight.get("completion_rate") or 0) >= float(
        twelve.get("completion_rate") or 0
    ) - 0.02
    recall_ok = float(eight.get("required_fact_recall_avg") or 0) >= float(
        twelve.get("required_fact_recall_avg") or 0
    ) - 0.02
    token_better = int(eight.get("total_tokens") or 0) < int(
        twelve.get("total_tokens") or 0
    )
    leaks_12 = int(twelve_payload.get("leaks") or 0)
    leaks_8 = int(eight_payload.get("leaks") or 0)
    decision = (
        "可考虑 recent=8"
        if completion_ok and recall_ok and token_better and leaks_8 <= leaks_12
        else "保持 recent=12"
    )
    print()
    print(
        f"完成率不降：{completion_ok}；事实召回不降：{recall_ok}；"
        f"token 更低：{token_better}；泄露不增：{leaks_8 <= leaks_12}"
    )
    print(f"结论：{decision}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
