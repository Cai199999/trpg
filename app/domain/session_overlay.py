"""对局期会话覆盖层（session overlay）。

生成期的 StoryPackage / run_sheet 视为只读正史；运行期由 LLM 提议物化的
dynamic 节点、recovery 节点与兜底 generated 结局写入本覆盖层，不反向改写生成包。
"""

from __future__ import annotations

import copy
from typing import Any

SESSION_OVERLAY_SCHEMA_VERSION = "session_overlay.v1"
RUNTIME_NODE_KINDS = ("dynamic", "recovery")


def ensure_overlay(state: dict[str, Any]) -> dict[str, Any]:
    overlay = state.get("session_overlay")
    if not isinstance(overlay, dict):
        overlay = {}
        state["session_overlay"] = overlay
    overlay.setdefault("schema_version", SESSION_OVERLAY_SCHEMA_VERSION)
    overlay.setdefault("dynamic_nodes", [])
    overlay.setdefault("recovery_nodes", [])
    overlay.setdefault("links", {})
    overlay.setdefault("generated_endings", [])
    return overlay


def _append_unique(items: list[Any], value: dict[str, Any]) -> list[Any]:
    node_id = str(value.get("id") or "")
    if node_id and any(
        isinstance(item, dict) and str(item.get("id") or "") == node_id
        for item in items
    ):
        return items
    return [*items, copy.deepcopy(value)]


def record_runtime_node(
    state: dict[str, Any],
    *,
    kind: str,
    node: dict[str, Any],
    source_id: str,
    link: dict[str, Any],
) -> dict[str, Any]:
    """把 dynamic/recovery 节点及其来源节点边写入覆盖层。"""
    overlay = ensure_overlay(state)
    bucket = "recovery_nodes" if kind == "recovery" else "dynamic_nodes"
    overlay[bucket] = _append_unique(list(overlay.get(bucket) or []), node)
    links_map = dict(overlay.get("links") or {})
    source_links = list(links_map.get(str(source_id)) or [])
    target_id = str(node.get("id") or "")
    link_copy = copy.deepcopy(link)
    if not any(
        isinstance(item, dict)
        and str(item.get("to") or "") == target_id
        and str(item.get("kind") or "") == str(link_copy.get("kind") or "")
        for item in source_links
    ):
        source_links.append(link_copy)
    links_map[str(source_id)] = source_links
    overlay["links"] = links_map
    return overlay


def record_runtime_link(
    state: dict[str, Any], source_id: str, link: dict[str, Any]
) -> dict[str, Any]:
    """把运行期新增边写入覆盖层（用于分支链末尾返回边等不伴随新节点的边）。"""
    overlay = ensure_overlay(state)
    links_map = dict(overlay.get("links") or {})
    source_links = list(links_map.get(str(source_id)) or [])
    link_copy = copy.deepcopy(link)
    if not any(
        isinstance(item, dict)
        and str(item.get("to") or "") == str(link_copy.get("to") or "")
        and str(item.get("kind") or "") == str(link_copy.get("kind") or "")
        and str(item.get("condition") or "")
        == str(link_copy.get("condition") or "")
        for item in source_links
    ):
        source_links.append(link_copy)
    links_map[str(source_id)] = source_links
    overlay["links"] = links_map
    return overlay


def record_generated_ending(state: dict[str, Any], ending: dict[str, Any]) -> None:
    overlay = ensure_overlay(state)
    overlay["generated_endings"] = _append_unique(
        list(overlay.get("generated_endings") or []), ending
    )


def overlay_counts(state: dict[str, Any] | None) -> dict[str, int]:
    state = state if isinstance(state, dict) else {}
    overlay = state.get("session_overlay")
    if not isinstance(overlay, dict):
        return {"dynamic_nodes": 0, "recovery_nodes": 0, "generated_endings": 0}
    return {
        "dynamic_nodes": len(overlay.get("dynamic_nodes") or []),
        "recovery_nodes": len(overlay.get("recovery_nodes") or []),
        "generated_endings": len(overlay.get("generated_endings") or []),
    }


def effective_run_sheet(
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None,
) -> dict[str, Any]:
    """把只读生成包与对局覆盖层合并成运行期视图（不修改入参）。"""
    base = copy.deepcopy(run_sheet or {})
    overlay = (
        state.get("session_overlay")
        if isinstance(state, dict) and isinstance(state.get("session_overlay"), dict)
        else {}
    )
    nodes = list(base.get("key_nodes") or [])
    by_id = {
        str(node.get("id") or ""): node
        for node in nodes
        if isinstance(node, dict) and node.get("id")
    }
    for key in ("dynamic_nodes", "recovery_nodes"):
        for node in overlay.get(key) or []:
            if not isinstance(node, dict) or not node.get("id"):
                continue
            node_id = str(node["id"])
            if node_id not in by_id:
                copied = copy.deepcopy(node)
                nodes.append(copied)
                by_id[node_id] = copied
    # P4 新走向：运行期授权写入的分支线索/事实/证物合并进运行期视图。
    overlay_clues = [
        item
        for item in (overlay.get("clues") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    if overlay_clues:
        clues = list(base.get("clues") or [])
        have_clue_ids = {
            str(item.get("id") or "")
            for item in clues
            if isinstance(item, dict) and item.get("id")
        }
        for clue in overlay_clues:
            clue_id = str(clue.get("id") or "")
            if clue_id and clue_id not in have_clue_ids:
                clues.append(copy.deepcopy(clue))
                have_clue_ids.add(clue_id)
        base["clues"] = clues
    overlay_facts = [
        item
        for item in (overlay.get("branch_facts") or [])
        if isinstance(item, dict) and item.get("id")
    ]
    if overlay_facts:
        base["branch_facts"] = copy.deepcopy(overlay_facts)
    links_map = overlay.get("links")
    if isinstance(links_map, dict):
        for source_id, links in links_map.items():
            source = by_id.get(str(source_id))
            if not isinstance(source, dict):
                continue
            existing = list(source.get("links") or [])
            for link in links or []:
                if not isinstance(link, dict):
                    continue
                duplicate = any(
                    isinstance(item, dict)
                    and str(item.get("to") or "") == str(link.get("to") or "")
                    and str(item.get("kind") or "") == str(link.get("kind") or "")
                    and str(item.get("condition") or "")
                    == str(link.get("condition") or "")
                    for item in existing
                )
                if not duplicate:
                    existing.append(copy.deepcopy(link))
            source["links"] = existing
    if nodes:
        base["key_nodes"] = nodes
    generated_endings = overlay.get("generated_endings") or []
    if generated_endings:
        endings = list(base.get("endings") or [])
        have = {
            str(item.get("id") or "")
            for item in endings
            if isinstance(item, dict)
        }
        for ending in generated_endings:
            if not isinstance(ending, dict) or not ending.get("id"):
                continue
            if str(ending["id"]) not in have:
                endings.append(copy.deepcopy(ending))
                have.add(str(ending["id"]))
        base["endings"] = endings
    return base


def strip_runtime_nodes(run_sheet: dict[str, Any] | None) -> dict[str, Any]:
    """移除运行期节点与指向运行期节点的边，返回只含正史内容的副本。"""
    result = copy.deepcopy(run_sheet or {})
    raw_nodes = list(result.get("key_nodes") or [])
    runtime_ids = {
        str(node.get("id") or "")
        for node in raw_nodes
        if isinstance(node, dict)
        and str(node.get("kind") or "") in RUNTIME_NODE_KINDS
    }
    cleaned: list[dict[str, Any]] = []
    for node in raw_nodes:
        if not isinstance(node, dict):
            continue
        if str(node.get("kind") or "") in RUNTIME_NODE_KINDS:
            continue
        item = copy.deepcopy(node)
        links = item.get("links")
        if isinstance(links, list):
            item["links"] = [
                link
                for link in links
                if not (
                    isinstance(link, dict)
                    and (
                        str(link.get("kind") or "") in RUNTIME_NODE_KINDS
                        or str(link.get("to") or "") in runtime_ids
                    )
                )
            ]
        cleaned.append(item)
    result["key_nodes"] = cleaned
    generated_endings = copy.deepcopy(result.get("endings") or [])
    if isinstance(generated_endings, list):
        existing = [
            item
            for item in generated_endings
            if not (
                isinstance(item, dict)
                and str(item.get("id") or "") == "ending_generated"
            )
        ]
        result["endings"] = existing
    return result
