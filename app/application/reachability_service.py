"""语义结局可达性：不只看图有没有边，还看结局条件能不能被满足。

结构检查（可达/不可达/环）回答“图上有没有路”；
本模块回答“以当前房间状态和剩余可探索节点，这个结局的条件有没有可能成立”。

只读、确定性，不调用 LLM：
- 从当前位置做结构可达遍历；
- 汇总可达节点能提供的线索、标记与可结算节点；
- 逐条结局评估 condition，支持 all/any/not 与既有条件语法；
- 返回每个结局的可达性、当前满足情况与阻塞原因。
"""

from __future__ import annotations

import re
from typing import Any

from app.domain.story_graph import condition_matches

_OUTCOME_PREFIXES = ("outcome:",)


def _nodes(run_sheet: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(node.get("id")): node
        for node in run_sheet.get("key_nodes", []) or []
        if node.get("id")
    }


def structural_reachable(
    run_sheet: dict[str, Any], current_node: str | None
) -> set[str]:
    """沿 links 遍历存在的节点，不考虑条件与关键词。"""
    nodes = _nodes(run_sheet)
    start = str(current_node or "")
    if start not in nodes:
        return set()
    reachable: set[str] = set()
    stack = [start]
    while stack:
        node_id = stack.pop()
        if node_id in reachable:
            continue
        reachable.add(node_id)
        for link in nodes[node_id].get("links") or []:
            target = str(link.get("to") or "")
            if target in nodes:
                stack.append(target)
    return reachable


def _resources_for(
    run_sheet: dict[str, Any], state: dict[str, Any], reachable: set[str]
) -> dict[str, Any]:
    """按一组可达节点汇总资源；供固定点遍历反复调用。"""
    nodes = _nodes(run_sheet)
    clues = set(str(clue) for clue in state.get("clues") or [])
    for clue in run_sheet.get("clues", []) or []:
        if str(clue.get("node_id") or "") in reachable and clue.get("id"):
            clues.add(str(clue["id"]))

    flags = set(str(flag) for flag in state.get("flags") or [])
    for node_id in reachable:
        node = nodes.get(node_id) or {}
        flags.update(str(flag) for flag in node.get("flags") or [])
        by_outcome = node.get("flags_by_outcome") or {}
        if isinstance(by_outcome, dict):
            for bucket in by_outcome.values():
                flags.update(str(flag) for flag in bucket or [])

    return {
        "reachable_nodes": sorted(reachable),
        "clues": sorted(clues),
        "flags": sorted(flags),
        "resolved_nodes": sorted(set(state.get("resolved_nodes") or []) | reachable),
    }


def semantic_reachable_nodes(
    run_sheet: dict[str, Any], state: dict[str, Any], current_node: str | None
) -> set[str]:
    """条件感知的固定点遍历：只把“条件可能满足”的边算进可达范围。

    条件里的 outcome 视为可达成（任意检定四态都可能出现），
    关键词不阻塞（玩家总能输入对应行动）；因此这里比结构遍历更保守。
    """
    nodes = _nodes(run_sheet)
    start = str(current_node or "")
    if start not in nodes:
        return set()
    reachable: set[str] = {start}
    while True:
        resources = _resources_for(run_sheet, state, reachable)
        added = False
        for node_id in list(reachable):
            for link in nodes[node_id].get("links") or []:
                target = str(link.get("to") or "")
                if target not in nodes or target in reachable:
                    continue
                value, _ = _eval_condition(link.get("condition"), resources)
                if value is not False:
                    reachable.add(target)
                    added = True
        if not added:
            return reachable


def available_resources(
    run_sheet: dict[str, Any], state: dict[str, Any], current_node: str | None
) -> dict[str, Any]:
    """汇总当前位置仍有可能拿到的线索、标记与可结算节点。"""
    reachable = semantic_reachable_nodes(run_sheet, state, current_node)
    return _resources_for(run_sheet, state, reachable)


def _eval_condition(
    condition: Any, resources: dict[str, Any]
) -> tuple[bool | None, list[str]]:
    """三态评估：True 可达 / False 不可达 / None 无法判断。"""
    if condition is None or condition == "":
        return True, []
    if isinstance(condition, (list, tuple)):
        results = [_eval_condition(item, resources) for item in condition]
        if any(value is False for value, _ in results):
            return False, _merge_reasons(results)
        if any(value is None for value, _ in results):
            return None, _merge_reasons(results)
        return True, []
    if isinstance(condition, dict):
        if "all" in condition:
            results = [
                _eval_condition(item, resources) for item in condition.get("all") or []
            ]
            if any(value is False for value, _ in results):
                return False, _merge_reasons(results)
            if any(value is None for value, _ in results):
                return None, _merge_reasons(results)
            return True, []
        if "any" in condition:
            results = [
                _eval_condition(item, resources) for item in condition.get("any") or []
            ]
            if any(value is True for value, _ in results):
                return True, []
            if any(value is None for value, _ in results):
                return None, _merge_reasons(results)
            return False, _merge_reasons(results)
        if "not" in condition:
            value, reasons = _eval_condition(condition.get("not"), resources)
            if value is None:
                return None, reasons
            return (not value), ([] if value else reasons)
        return None, [f"不支持的复合条件：{condition}"]

    text = str(condition).strip()
    if not text:
        return True, []

    reachable = set(resources.get("reachable_nodes") or [])
    resolved = set(resources.get("resolved_nodes") or [])
    clues = set(resources.get("clues") or [])
    flags = set(resources.get("flags") or [])

    if text.startswith(_OUTCOME_PREFIXES):
        # 任何结局都允许通过一次成功/失败检定达成，四态不作为阻塞。
        return True, []
    if text.startswith("resolved:"):
        node_id = text.split(":", 1)[1]
        return (node_id in resolved or node_id in reachable), [f"节点 {node_id} 不可达"]
    if text.startswith("failed:"):
        node_id = text.split(":", 1)[1]
        return (node_id in reachable), [f"节点 {node_id} 不可达"]
    if text.startswith("clue:"):
        clue_id = text.split(":", 1)[1]
        return (clue_id in clues), [f"线索 {clue_id} 不在剩余可探索节点中"]
    if text.startswith("flag:"):
        flag = text.split(":", 1)[1]
        return (flag in flags), [f"标记 {flag} 无法由剩余节点产生"]
    if text.startswith("node:"):
        parts = text.split(":")
        node_id = parts[1] if len(parts) > 1 else ""
        return (node_id in reachable), [f"节点 {node_id} 不可达"]

    clue_count = re.fullmatch(r"clues\s*>=\s*(\d+)", text)
    if clue_count:
        needed = int(clue_count.group(1))
        return (len(clues) >= needed), [f"线索只有 {len(clues)} 条，需要 {needed} 条"]

    if text.endswith("_resolved"):
        node_id = text[: -len("_resolved")]
        return (node_id in resolved or node_id in reachable), [f"节点 {node_id} 不可达"]
    if text.endswith("_failed"):
        node_id = text[: -len("_failed")]
        return (node_id in reachable), [f"节点 {node_id} 不可达"]

    return None, [f"无法判断条件：{text}"]


def _merge_reasons(results: list[tuple[bool | None, list[str]]]) -> list[str]:
    reasons: list[str] = []
    for _, items in results:
        reasons.extend(items)
    return list(dict.fromkeys(reasons))


def ending_reachability(
    run_sheet: dict[str, Any], state: dict[str, Any], current_node: str | None
) -> dict[str, Any]:
    """评估每个结局的语义可达性；关键词结局视为玩家可随时输入。"""
    resources = available_resources(run_sheet, state, current_node)
    items: list[dict[str, Any]] = []
    reachable_ids: list[str] = []

    for ending in run_sheet.get("endings", []) or []:
        status, reasons = _eval_condition(ending.get("condition"), resources)
        keyword_ok = True  # 关键词由玩家行动触发，不作为资源阻塞
        reachable = bool(status) and keyword_ok
        if reachable:
            reachable_ids.append(str(ending.get("id") or ""))
        items.append(
            {
                "id": ending.get("id"),
                "summary": str(ending.get("summary") or "")[:160],
                "reachable": reachable,
                "unknown": status is None,
                "reasons": [] if reachable else reasons,
                "keywords": list(ending.get("keywords") or []),
                "condition": ending.get("condition"),
                "condition_matches_now": any(
                    condition_matches(ending.get("condition"), state, outcome)
                    for outcome in ("success", "failure", "auto")
                ),
            }
        )

    return {
        "resources": {
            "reachable_nodes": resources["reachable_nodes"],
            "clue_count": len(resources["clues"]),
            "clues": resources["clues"],
            "flags": resources["flags"],
        },
        "reachable_ending_ids": reachable_ids,
        "blocked_ending_ids": [item["id"] for item in items if not item["reachable"]],
        "unknown_ending_ids": [item["id"] for item in items if item["unknown"]],
        "endings": items,
    }
