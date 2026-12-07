"""A2A 只读指标：从 a2a.* 事件汇总成功率、重试率、延迟与 token。

边界：
- 只读事件，不改任何状态；
- 不依赖数据库，方便单测与回放；
- 指标按 (from_agent, to_agent, task) 分组。
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int(round((pct / 100) * len(ordered))) - 1))
    return round(ordered[index], 2)


def _tokens(payload: dict[str, Any]) -> tuple[int, int]:
    usage = payload.get("usage") or {}
    if not isinstance(usage, dict):
        return 0, 0
    return int(usage.get("prompt_tokens") or 0), int(
        usage.get("completion_tokens") or 0
    )


class A2AMetricsService:
    def summarize(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        requested: dict[str, dict[str, Any]] = {}
        responses: list[dict[str, Any]] = []
        feedback_items: list[dict[str, Any]] = []
        retried = 0
        for event in events:
            event_type = str(event.get("type") or "")
            payload = event.get("payload") or {}
            if not isinstance(payload, dict):
                continue
            if event_type == "a2a.requested":
                request_id = str(payload.get("request_id") or "")
                if request_id:
                    requested[request_id] = payload
            elif event_type == "a2a.retried":
                retried += 1
            elif event_type == "a2a.responded":
                responses.append(payload)
            elif event_type == "a2a.feedback":
                feedback_items.append(payload)

        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
        for payload in responses:
            key = (
                str(payload.get("from_agent") or ""),
                str(payload.get("to_agent") or ""),
                str(payload.get("task") or ""),
            )
            groups[key].append(payload)

        feedback_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(
            list
        )
        for payload in feedback_items:
            key = (
                str(payload.get("from_agent") or ""),
                str(payload.get("to_agent") or ""),
                str(payload.get("task") or ""),
            )
            feedback_groups[key].append(payload)

        by_agent: dict[str, dict[str, Any]] = {}
        total_ok = 0
        total_tokens = 0
        for (from_agent, to_agent, task), items in groups.items():
            statuses = Counter(str(item.get("status") or "failed") for item in items)
            latencies = [float(item.get("latency_ms") or 0) for item in items]
            prompt_tokens = 0
            completion_tokens = 0
            for item in items:
                p_tokens, c_tokens = _tokens(item)
                prompt_tokens += p_tokens
                completion_tokens += c_tokens
            total = len(items)
            ok = statuses.get("ok", 0)
            total_ok += ok
            total_tokens += prompt_tokens + completion_tokens
            group_feedback = feedback_groups.get((from_agent, to_agent, task), [])
            group_verdicts = Counter(
                str(item.get("verdict") or "") for item in group_feedback
            )
            feedback_total = len(group_feedback)
            label = f"{from_agent}->{to_agent}:{task}"
            by_agent[label] = {
                "from_agent": from_agent,
                "to_agent": to_agent,
                "task": task,
                "total": total,
                "ok": ok,
                "retryable": statuses.get("retryable", 0),
                "rejected": statuses.get("rejected", 0),
                "failed": statuses.get("failed", 0),
                "success_rate": round(ok / total, 3) if total else 0.0,
                "p50_latency_ms": _percentile(latencies, 50),
                "p95_latency_ms": _percentile(latencies, 95),
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "tokens": prompt_tokens + completion_tokens,
                "feedback_total": feedback_total,
                "feedback_accept": group_verdicts.get("accept", 0),
                "feedback_revise": group_verdicts.get("revise", 0),
                "feedback_reject": group_verdicts.get("reject", 0),
                "feedback_acceptance_rate": (
                    round(group_verdicts.get("accept", 0) / feedback_total, 3)
                    if feedback_total
                    else 0.0
                ),
            }

        total = len(responses)
        feedback_verdicts = Counter(
            str(item.get("verdict") or "") for item in feedback_items
        )
        feedback_total = len(feedback_items)
        return {
            "requested": len(requested),
            "responded": total,
            "retried": retried,
            "retry_rate": round(retried / max(1, len(requested)), 3),
            "success_rate": round(total_ok / total, 3) if total else 0.0,
            "tokens": total_tokens,
            "feedback": {
                "total": feedback_total,
                "accept": feedback_verdicts.get("accept", 0),
                "revise": feedback_verdicts.get("revise", 0),
                "reject": feedback_verdicts.get("reject", 0),
                "acceptance_rate": (
                    round(feedback_verdicts.get("accept", 0) / feedback_total, 3)
                    if feedback_total
                    else 0.0
                ),
                "by_reason": dict(
                    Counter(
                        str(item.get("reason_code") or "other")
                        for item in feedback_items
                    )
                ),
            },
            "by_agent": by_agent,
        }
