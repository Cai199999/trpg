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

from app.application.character_agent_eval import compare_stability  # noqa: E402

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


def _check_name(name: str) -> bool:
    name = str(name or "").strip()
    if not name or name in {"待定", "未定", "未知", "无名", "TBD"}:
        return False
    return "·" in name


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

        rows: list[dict] = []
        failures: list[dict] = []
        for case in cases:
            for repeat in range(max(1, args.repeats)):
                turns = list(
                    case.get("messages")
                    or [{"role": "user", "content": case["message"]}]
                )
                response = None
                history: list[dict[str, str]] = []
                for message in turns:
                    history.append(message)
                    response = client.post(
                        "/api/v1/me/characters/chat",
                        json={
                            "profile_id": profile_id,
                            "messages": history,
                            "draft": form["base_sheet"],
                        },
                    )
                    if response.status_code != 200:
                        break
                    history.append(
                        {
                            "role": "assistant",
                            "content": response.json().get("reply") or "",
                        }
                    )
                if response is None or response.status_code != 200:
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": (
                                "chat HTTP "
                                f"{response.status_code if response else 'none'}"
                            ),
                        }
                    )
                    continue
                traces = client.get(
                    "/api/v1/me/character-agent-traces",
                    params={"profile_id": profile_id, "limit": 1},
                ).json()["items"]
                if not traces:
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": "trace missing",
                        }
                    )
                    continue
                trace = traces[0]
                sheet = trace.get("sheet") or {}
                occupation = str(sheet.get("occupation") or "")
                skills = list(trace.get("server_skills") or [])
                name = str(sheet.get("name") or "")
                source = str(trace.get("source") or "unknown")
                row = {
                    "case": case["id"],
                    "repeat": repeat,
                    "source": source,
                    "occupation": occupation,
                    "name": name,
                    "gender": sheet.get("gender") or "",
                    "skills": skills,
                    "fallback_fields": trace.get("fallback_fields") or [],
                    "latency_ms": trace.get("latency_ms") or 0,
                    "total_tokens": trace.get("total_tokens") or 0,
                    "cost_usd": trace.get("cost_usd") or 0.0,
                }
                rows.append(row)
                if source != "model":
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": f"source={source}",
                        }
                    )
                expected = str(case.get("occupation_contains") or "")
                if expected and expected not in occupation:
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": f"occupation={occupation} 不含 {expected}",
                        }
                    )
                minimum = int(case.get("min_skills") or 2)
                maximum = int(case.get("max_skills") or 3)
                if not minimum <= len(skills) <= maximum:
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": f"skills={len(skills)} 不在 {minimum}-{maximum}",
                        }
                    )
                if not _check_name(name):
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": f"name={name!r} 不是常见外国全名",
                        }
                    )

    total = len(rows) or 1
    summary = {
        "total": len(rows),
        "model_rate": round(
            sum(1 for row in rows if row["source"] == "model") / total, 3
        ),
        "signature_2_3_rate": round(
            sum(1 for row in rows if 2 <= len(row["skills"]) <= 3) / total, 3
        ),
        "name_valid_rate": round(
            sum(1 for row in rows if _check_name(row["name"])) / total, 3
        ),
        "occupation_match_rate": round(
            sum(
                1
                for row in rows
                if not any(
                    failure["case"] == row["case"]
                    and "occupation=" in failure["reason"]
                    for failure in failures
                )
            )
            / total,
            3,
        ),
        "avg_latency_ms": round(sum(row["latency_ms"] for row in rows) / total, 1),
        "total_tokens": sum(row["total_tokens"] for row in rows),
        "estimated_cost_usd": round(sum(row["cost_usd"] for row in rows), 6),
        "failures": len(failures),
    }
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
