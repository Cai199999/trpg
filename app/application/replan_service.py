"""卡关重规划：在“提示已耗尽且条件仍不满足”时，给当前节点开一条恢复边。

边界：
- 只在 LLM 已经调用 resolve_node 时生效，不额外调用 LLM；
- 不修改剧情图数据，只在本次结算时放宽一条既有 link 的条件/关键词；
- 只在同一节点提示次数耗尽或重复失败达到阈值后触发；
- 每次推进后引导计数清零，避免连续放宽。
"""

from __future__ import annotations

from typing import Any

from app.domain.story_graph import condition_matches


def replan_eligible(
    state: dict[str, Any], node_id: str | None, threshold: int
) -> tuple[bool, str]:
    """判断当前节点是否已经卡到需要重规划。"""
    if not node_id or threshold <= 0:
        return False, ""
    attempts = state.get("guide_attempts") or {}
    hint_count = int(attempts.get(node_id) or 0) if isinstance(attempts, dict) else 0
    if hint_count >= threshold:
        return True, "guide_attempts_exhausted"

    entries = state.get("node_attempts") or {}
    attempts_for_node = entries.get(node_id) if isinstance(entries, dict) else None
    if isinstance(attempts_for_node, dict):
        attempts_for_node = [attempts_for_node]
    repeated = len(attempts_for_node) if isinstance(attempts_for_node, list) else 0
    turns = int(state.get("turns_since_progress", 0) or 0)
    if repeated >= threshold and turns >= threshold:
        return True, "repeated_failures"
    return False, ""


def choose_recovery_link(
    run_sheet: dict[str, Any],
    node: dict[str, Any],
    state: dict[str, Any],
    outcome: str,
    action: str,
) -> dict[str, Any] | None:
    """挑一条最接近可用的既有 link，放宽它的条件/关键词。

    优先级：
    1. 条件已满足、只是关键词没命中（放宽成本最低）；
    2. 目标节点尚未结算；
    3. 原文顺序靠前。
    """
    nodes = {
        str(item.get("id")): item
        for item in run_sheet.get("key_nodes", []) or []
        if item.get("id")
    }
    resolved = set(state.get("resolved_nodes") or [])
    scored: list[tuple[int, int, int, dict[str, Any], bool]] = []
    for index, link in enumerate(node.get("links") or []):
        target = str(link.get("to") or "")
        if target not in nodes:
            continue
        condition_met = condition_matches(link.get("condition"), state, outcome)
        already_resolved = target in resolved
        scored.append(
            (
                0 if condition_met else 1,
                1 if already_resolved else 0,
                index,
                link,
                condition_met,
            )
        )
    if not scored:
        return None

    scored.sort(key=lambda item: (item[0], item[1], item[2]))
    _, _, _, link, condition_met = scored[0]
    return {
        "triggered": True,
        "to": link.get("to"),
        "kind": link.get("kind"),
        "condition": link.get("condition"),
        "condition_met": condition_met,
        "keywords": list(link.get("keywords") or []),
        "exclude_keywords": list(link.get("exclude_keywords") or []),
        "action": action[:200],
    }
