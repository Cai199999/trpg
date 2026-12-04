"""故事 Agent 风格指标：把 AI 一局与真实 CoC 数据做同口径对比。"""

from __future__ import annotations

from typing import Any

HOOK_WORDS = ("突然", "就在这时", "门外", "身后", "远处", "你听见", "你看到")


def metrics_from_events(
    events: list[dict[str, Any]], duration_min: float
) -> dict[str, Any]:
    checks = [event for event in events if event.get("type") == "check.resolved"]
    actions = [event for event in events if event.get("type") == "action.declared"]
    narrations = [
        event for event in events if event.get("type") == "narrative.completed"
    ]
    narration_texts = [
        str((event.get("payload") or {}).get("text") or "") for event in narrations
    ]
    total_texts = len(actions) + len(narrations) or 1
    hooks = sum(
        1 for text in narration_texts if any(word in text for word in HOOK_WORDS)
    )
    return {
        "duration_min": round(duration_min, 1),
        "checks": len(checks),
        "checks_per_10min": round(len(checks) / max(duration_min / 10, 0.1), 2),
        "player_actions": len(actions),
        "gm_narrations": len(narrations),
        "player_ratio": round(len(actions) / total_texts, 3),
        "gm_ratio": round(len(narrations) / total_texts, 3),
        "hook_count": hooks,
        "hook_rate": round(hooks / max(len(narrations), 1), 3),
        "avg_narration_chars": round(
            sum(len(text) for text in narration_texts) / max(len(narration_texts), 1),
            1,
        ),
    }
