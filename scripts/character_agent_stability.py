"""角色 Agent 真实模型稳定性采样。

前置：
    CoC 服务在 127.0.0.1:8901 运行，且已配置真实模型。

用法：
    .venv/bin/python scripts/character_agent_stability.py --repeats 1
    .venv/bin/python scripts/character_agent_stability.py --repeats 3 --mock
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.character_agent_eval import (  # noqa: E402
    compare_stability,
    sample_cases,
)

DEFAULT_CASES = ROOT / "data" / "golden" / "character_agent" / "cases.json"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="角色 Agent 稳定性采样")
    parser.add_argument("--base-url", default="http://127.0.0.1:8901")
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--profile", type=int, default=0)
    parser.add_argument("--case", action="append", default=[])
    parser.add_argument("--baseline")
    parser.add_argument("--write-baseline")
    parser.add_argument("--out", default=str(ROOT / "data" / "eval"))
    return parser.parse_args()


def load_cases(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return list(data.get("cases") or [])


def main() -> int:
    args = parse_args()
    cases = load_cases(args.cases)
    if args.case:
        selected = set(args.case)
        cases = [case for case in cases if case["id"] in selected]
    with httpx.Client(base_url=args.base_url, timeout=120.0) as client:
        me = client.get("/api/v1/me").json()
        profile_id = args.profile or int(me["active_profile"]["id"])
        form = client.get(
            "/api/v1/me/characters/form", params={"profile_id": profile_id}
        ).json()

        def ask(case: dict, history: list[dict[str, str]]) -> dict:
            """一次 chat + 最新 trace；失败抛错交给 sample_cases 记录。"""
            response = client.post(
                "/api/v1/me/characters/chat",
                json={
                    "profile_id": profile_id,
                    "messages": history,
                    "draft": form["base_sheet"],
                },
            )
            if response.status_code != 200:
                raise RuntimeError(f"chat HTTP {response.status_code}")
            body = response.json()
            traces = client.get(
                "/api/v1/me/character-agent-traces",
                params={"profile_id": profile_id, "limit": 1},
            ).json()["items"]
            if not traces:
                raise RuntimeError("trace missing")
            trace = traces[0]
            return {
                "reply": body.get("reply") or "",
                "sheet": trace.get("sheet") or {},
                "source": trace.get("source") or "unknown",
                "server_skills": trace.get("server_skills") or [],
                "fallback_fields": trace.get("fallback_fields") or [],
                "latency_ms": trace.get("latency_ms") or 0,
                "total_tokens": trace.get("total_tokens") or 0,
                "cost_usd": trace.get("cost_usd") or 0.0,
            }

        sampled = sample_cases(cases, args.repeats, ask)

    summary = sampled["summary"]
    rows = sampled["rows"]
    failures = sampled["failures"]
    hard_fail = bool(failures)
    if summary["model_rate"] < 0.7:
        hard_fail = True
    if summary["signature_2_3_rate"] < 0.7:
        hard_fail = True
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "base_url": args.base_url,
        "repeats": args.repeats,
        "summary": summary,
        "failures": failures,
        "rows": rows,
    }
    if args.write_baseline:
        baseline_path = Path(args.write_baseline)
        baseline_path.parent.mkdir(parents=True, exist_ok=True)
        baseline_path.write_text(
            json.dumps(
                {
                    "generated_at": report["generated_at"],
                    "cases": [case["id"] for case in cases],
                    "summary": summary,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        print(f"[stability] baseline={baseline_path}")

    if args.baseline:
        baseline = json.loads(Path(args.baseline).read_text(encoding="utf-8"))
        comparison = compare_stability(summary, baseline)
        report["comparison"] = comparison
        report["baseline"] = args.baseline
        if comparison["regression"]:
            hard_fail = True

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"character_agent_stability_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"[stability] report={out}")
    return 1 if hard_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
