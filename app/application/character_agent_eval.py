"""角色 Agent 稳定性采样与回归比较。

边界：
- 采样通过注入的 ``ask`` 回调完成，可走 HTTP 或进程内服务；
- 比较指标时不调用模型；
- 失败数必须不增加；
- 成功率下降超过阈值即回归；
- 延迟/成本允许小幅波动，避免网络抖动误报。
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def compare_stability(
    current: dict[str, Any],
    baseline: dict[str, Any],
    *,
    max_rate_drop: float = 0.05,
    max_latency_increase: float = 0.25,
    max_cost_increase: float = 0.25,
) -> dict[str, Any]:
    base = baseline.get("summary") or baseline
    reasons: list[str] = []

    for key in (
        "model_rate",
        "signature_2_3_rate",
        "name_valid_rate",
        "occupation_match_rate",
    ):
        if float(current.get(key) or 0) < float(base.get(key) or 0) - max_rate_drop:
            reasons.append(f"{key} 下降超过阈值")

    base_latency = float(base.get("avg_latency_ms") or 0)
    if base_latency and float(current.get("avg_latency_ms") or 0) > base_latency * (
        1 + max_latency_increase
    ):
        reasons.append("avg_latency_ms 上升超过阈值")

    base_cost = float(base.get("estimated_cost_usd") or 0)
    if base_cost and float(current.get("estimated_cost_usd") or 0) > base_cost * (
        1 + max_cost_increase
    ):
        reasons.append("estimated_cost_usd 上升超过阈值")

    if int(current.get("failures") or 0) > int(base.get("failures") or 0):
        reasons.append("失败数增加")

    return {
        "regression": bool(reasons),
        "reasons": reasons,
        "deltas": {
            key: round(float(current.get(key) or 0) - float(base.get(key) or 0), 6)
            for key in (
                "model_rate",
                "signature_2_3_rate",
                "name_valid_rate",
                "occupation_match_rate",
                "avg_latency_ms",
                "estimated_cost_usd",
                "failures",
            )
        },
    }


def check_name(name: str) -> bool:
    """常见外国全名的最低校验：非空、非占位、包含中点。"""
    text = str(name or "").strip()
    if not text or text in {"待定", "未定", "未知", "无名", "TBD"}:
        return False
    return "·" in text


def _sample_row(
    case: dict[str, Any], repeat: int, result: dict[str, Any]
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """把一次角色 Agent 结果压成指标行，并返回该样本的失败原因。"""
    sheet = result.get("sheet") or {}
    occupation = str(sheet.get("occupation") or "")
    skills = list(result.get("server_skills") or [])
    name = str(sheet.get("name") or "")
    source = str(result.get("source") or "unknown")
    row = {
        "case": case["id"],
        "repeat": repeat,
        "source": source,
        "occupation": occupation,
        "name": name,
        "gender": sheet.get("gender") or "",
        "skills": skills,
        "fallback_fields": result.get("fallback_fields") or [],
        "latency_ms": result.get("latency_ms") or 0,
        "total_tokens": result.get("total_tokens") or 0,
        "cost_usd": result.get("cost_usd") or 0.0,
    }

    failures: list[dict[str, Any]] = []
    if source != "model":
        failures.append(
            {"case": case["id"], "repeat": repeat, "reason": f"source={source}"}
        )
    expected = str(case.get("occupation_contains") or "")
    row["occupation_expected"] = expected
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
    if not check_name(name):
        failures.append(
            {
                "case": case["id"],
                "repeat": repeat,
                "reason": f"name={name!r} 不是常见外国全名",
            }
        )
    return row, failures


def summarize_rows(rows: list[dict[str, Any]], failures: list[dict[str, Any]]) -> dict:
    """汇总稳定性指标；口径与历史基线保持一致。"""
    total = len(rows) or 1
    return {
        "total": len(rows),
        "model_rate": round(
            sum(1 for row in rows if row["source"] == "model") / total, 3
        ),
        "signature_2_3_rate": round(
            sum(1 for row in rows if 2 <= len(row["skills"]) <= 3) / total, 3
        ),
        "name_valid_rate": round(
            sum(1 for row in rows if check_name(row["name"])) / total, 3
        ),
        "occupation_match_rate": round(
            sum(
                1
                for row in rows
                if not row.get("occupation_expected")
                or row["occupation_expected"] in row["occupation"]
            )
            / total,
            3,
        ),
        "avg_latency_ms": round(
            sum(float(row["latency_ms"] or 0) for row in rows) / total, 1
        ),
        "total_tokens": sum(int(row["total_tokens"] or 0) for row in rows),
        "estimated_cost_usd": round(
            sum(float(row["cost_usd"] or 0) for row in rows), 6
        ),
        "failures": len(failures),
    }


def sample_cases(
    cases: list[dict[str, Any]],
    repeats: int,
    ask: Callable[[dict[str, Any], list[dict[str, str]]], dict[str, Any]],
) -> dict[str, Any]:
    """跑角色 Agent 稳定性用例。

    ``ask(case, history)`` 返回一次 chat 的结构化结果，至少包含
    ``reply``、``sheet``、``source``、``server_skills``、``latency_ms``、
    ``total_tokens`` 与 ``cost_usd``。HTTP 版与进程内版共用此函数，
    确保飞轮与独立稳定性脚本口径一致。
    """
    rows: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    for case in cases:
        for repeat in range(max(1, repeats)):
            turns = list(
                case.get("messages")
                or [{"role": "user", "content": case.get("message") or ""}]
            )
            history: list[dict[str, str]] = []
            result: dict[str, Any] | None = None
            for message in turns:
                history.append(message)
                try:
                    result = ask(case, history)
                except Exception as exc:  # 采样失败要记录，而不是中断整轮
                    failures.append(
                        {
                            "case": case["id"],
                            "repeat": repeat,
                            "reason": f"chat: {exc}",
                        }
                    )
                    result = None
                    break
                history.append(
                    {"role": "assistant", "content": str(result.get("reply") or "")}
                )
            if result is None:
                continue
            row, row_failures = _sample_row(case, repeat, result)
            rows.append(row)
            failures.extend(row_failures)
    return {
        "summary": summarize_rows(rows, failures),
        "rows": rows,
        "failures": failures,
    }
