"""A2A 黄金集、回放与 A/B 评测。

边界：
- 只读：不调用数据库、不改游戏状态；
- executor 是一个可替换的调用函数，便于接真实 Agent、Mock 或离线回放；
- 评测只比较状态/错误码/validator/输出片段，不做主观打分；
- A/B 只给结论与门槛，不自动改提示词或模型。
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

Executor = Callable[["A2ACase"], dict[str, Any]]


@dataclass(frozen=True)
class A2ACase:
    id: str
    task: str
    from_agent: str
    to_agent: str
    input: dict[str, Any] = field(default_factory=dict)
    expected: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    seed: int | None = None

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "A2ACase":
        return cls(
            id=str(raw.get("id") or ""),
            task=str(raw.get("task") or ""),
            from_agent=str(raw.get("from_agent") or ""),
            to_agent=str(raw.get("to_agent") or ""),
            input=dict(raw.get("input") or {}),
            expected=dict(raw.get("expected") or {}),
            tags=tuple(str(item) for item in raw.get("tags") or ()),
            seed=int(raw["seed"]) if raw.get("seed") is not None else None,
        )


def load_cases(path: str | Path) -> list[A2ACase]:
    """支持 JSON 数组 / {"cases": [...]} / JSONL。"""
    target = Path(path)
    text = target.read_text(encoding="utf-8")
    if target.suffix == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        data = json.loads(text)
        rows = data.get("cases", []) if isinstance(data, dict) else data
    return [A2ACase.from_dict(row) for row in rows if isinstance(row, dict)]


def _expectations(case: A2ACase, response: dict[str, Any]) -> list[str]:
    expected = case.expected
    failures: list[str] = []
    expected_status = expected.get("status")
    actual_status = str(response.get("status") or "")
    if expected_status and actual_status != expected_status:
        failures.append(
            f"status: expected {expected_status}, got {actual_status or 'empty'}"
        )
    expected_code = expected.get("error_code")
    actual_code = str(response.get("error_code") or "")
    if expected_code and actual_code != expected_code:
        failures.append(
            f"error_code: expected {expected_code}, got {actual_code or 'empty'}"
        )
    expected_validator = expected.get("validator_ok")
    if expected_validator is not None:
        validator = response.get("validator") or {}
        actual_validator = (
            bool(validator.get("ok")) if isinstance(validator, dict) else False
        )
        if actual_validator != bool(expected_validator):
            failures.append(
                f"validator_ok: expected {expected_validator}, got {actual_validator}"
            )
    output_contains = expected.get("output_contains") or {}
    if isinstance(output_contains, dict):
        output = response.get("output") or {}
        if not isinstance(output, dict):
            failures.append("output: expected object")
        else:
            for key, value in output_contains.items():
                if output.get(key) != value:
                    failures.append(
                        f"output.{key}: expected {value!r}, got {output.get(key)!r}"
                    )
    return failures


class A2AEvalService:
    def run(self, cases: list[A2ACase], executor: Executor) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        by_task: dict[str, Counter] = defaultdict(Counter)
        by_tag: dict[str, Counter] = defaultdict(Counter)
        failures: list[dict[str, Any]] = []

        for case in cases:
            try:
                response = executor(case)
                if not isinstance(response, dict):
                    response = {
                        "status": "failed",
                        "error_code": "InvalidResponse",
                        "error_message": "executor 未返回 dict",
                    }
            except Exception as exc:  # executor 异常视为 failed
                response = {
                    "status": "failed",
                    "error_code": exc.__class__.__name__,
                    "error_message": str(exc)[:1000],
                }
            issues = _expectations(case, response)
            passed = not issues
            result = {
                "id": case.id,
                "task": case.task,
                "passed": passed,
                "status": str(response.get("status") or ""),
                "error_code": response.get("error_code"),
                "failures": issues,
                "response": response,
            }
            results.append(result)
            by_task[case.task]["total"] += 1
            by_task[case.task]["passed"] += int(passed)
            for tag in case.tags or ("untagged",):
                by_tag[tag]["total"] += 1
                by_tag[tag]["passed"] += int(passed)
            if not passed:
                failures.append(
                    {
                        "id": case.id,
                        "task": case.task,
                        "issues": issues,
                    }
                )

        total = len(results)
        passed = sum(1 for item in results if item["passed"])
        return {
            "total": total,
            "passed": passed,
            "failed": total - passed,
            "pass_rate": round(passed / total, 3) if total else 0.0,
            "by_task": {
                task: {
                    "total": counts["total"],
                    "passed": counts["passed"],
                    "pass_rate": (
                        round(counts["passed"] / counts["total"], 3)
                        if counts["total"]
                        else 0.0
                    ),
                }
                for task, counts in by_task.items()
            },
            "by_tag": {
                tag: {
                    "total": counts["total"],
                    "passed": counts["passed"],
                    "pass_rate": (
                        round(counts["passed"] / counts["total"], 3)
                        if counts["total"]
                        else 0.0
                    ),
                }
                for tag, counts in by_tag.items()
            },
            "failures": failures,
            "results": results,
        }

    def compare(
        self,
        cases: list[A2ACase],
        baseline_executor: Executor,
        candidate_executor: Executor,
        *,
        min_pass_rate: float = 0.9,
        max_pass_rate_drop: float = 0.05,
    ) -> dict[str, Any]:
        baseline = self.run(cases, baseline_executor)
        candidate = self.run(cases, candidate_executor)
        delta = round(candidate["pass_rate"] - baseline["pass_rate"], 3)
        reasons: list[str] = []
        if candidate["pass_rate"] < min_pass_rate:
            reasons.append(f"pass_rate {candidate['pass_rate']} < min {min_pass_rate}")
        if delta < -abs(max_pass_rate_drop):
            reasons.append(
                f"pass_rate dropped {delta} (max drop {-abs(max_pass_rate_drop)})"
            )
        return {
            "baseline": {
                key: baseline[key]
                for key in ("total", "passed", "failed", "pass_rate", "by_task")
            },
            "candidate": {
                key: candidate[key]
                for key in ("total", "passed", "failed", "pass_rate", "by_task")
            },
            "delta": delta,
            "regression": bool(reasons),
            "reasons": reasons,
            "candidate_failures": candidate["failures"],
        }
