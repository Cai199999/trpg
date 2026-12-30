"""运行期动态分支状态：挂起主线、记录分支节点与返回摘要，可回放可审计。

状态放在房间 state_json 的 ``dynamic_branch``：
- ``active``：当前进行中的分支（含锚点、返回目标、节点列表、已用回合、深度）；
- ``history``：已完成分支的摘要（供主线恢复上下文与审计）；
- ``count``：本房间已进入过的分支数（受 story_dynamic_branch_max_rooms 限制）。
分支节点仍通过 session_overlay 作为 dynamic 节点落库，不修改生成期正史。

P4 新走向（同一故事世界内生成完整新走向，非独立故事）：
- ``mode="return"``：现有临时侧场景，必须回到锚点/原目标；
- ``mode="fork"`` / ``mode="ending"``：进入后成为新的当前主线走向（``role="new_mainline"``），
  原主线未走完的节点归档为 ``archived_path``（不删除、不修改正史），
  可继续按需生成新节点与受控分支事实/线索，直到收束为新的 generated 结局。
"""

from __future__ import annotations

import copy
import re
from datetime import datetime, timezone
from typing import Any

BRANCH_SCHEMA_VERSION = "dynamic_branch.v2"

BRANCH_MODE_RETURN = "return"
BRANCH_MODE_FORK = "fork"
BRANCH_MODE_ENDING = "ending"
NEW_MAINLINE_MODES = (BRANCH_MODE_FORK, BRANCH_MODE_ENDING)
BRANCH_MODE_SIDE_SCENE_ROLE = "side_scene"
BRANCH_MODE_NEW_MAINLINE_ROLE = "new_mainline"

BRANCH_FACT_KINDS = ("clue", "fact", "evidence")
PRE_FORK_STATE_KEYS = (
    "current_node_id",
    "clues",
    "resolved_nodes",
    "flags",
    "clock_min",
    "ending_id",
    "ending",
    "ending_title",
    "ending_kind",
    "ending_source",
    "ending_epilogue",
    "clue_meta",
)

# 临时发散分支（return）不得改动正史：返回/回滚时恢复这些主线状态键，
# 并移除分支临时节点/边；分支历史摘要保留在 dynamic_branch.history。
TEMP_BRANCH_RESTORE_KEYS = (
    "clues",
    "conclusions",
    "flags",
    "hook_status",
    "hook_resolutions",
    "hook_events_fired",
    "hook_pending",
    "hook_meta",
    "ending_id",
    "ending",
    "ending_epilogue",
    "resolved_nodes",
    "node_beats",
    "failed_nodes",
    "node_outcomes",
    "world_clock_min",
    "clock_min",
    "case_facts",
)


def snapshot_temp_branch_state(state: dict[str, Any]) -> dict[str, Any]:
    data = state if isinstance(state, dict) else {}
    return {
        "keys": list(TEMP_BRANCH_RESTORE_KEYS),
        "present": [key for key in TEMP_BRANCH_RESTORE_KEYS if key in data],
        "values": {
            key: copy.deepcopy(data[key])
            for key in TEMP_BRANCH_RESTORE_KEYS
            if key in data
        },
        "captured_at": _now_iso(),
    }


def restore_temp_branch_state(
    state: dict[str, Any], snapshot: dict[str, Any] | None, *, branch_id: str = ""
) -> dict[str, Any]:
    """恢复临时分支开始前的主线状态并清理分支临时节点/边（保留分支历史摘要）。"""
    data = state if isinstance(state, dict) else {}
    snap = snapshot if isinstance(snapshot, dict) else {}
    present = set(str(item) for item in (snap.get("present") or []))
    values = snap.get("values") if isinstance(snap.get("values"), dict) else {}
    keys = [
        str(item)
        for item in (snap.get("keys") or TEMP_BRANCH_RESTORE_KEYS)
        if str(item) in TEMP_BRANCH_RESTORE_KEYS
    ]
    for key in keys:
        if key in present and key in values:
            data[key] = copy.deepcopy(values[key])
        elif key not in present:
            data.pop(key, None)
    target_branch = str(branch_id or "")
    overlay = data.get("session_overlay")
    removed_node_ids: set[str] = set()
    if isinstance(overlay, dict):
        for bucket in ("clues", "branch_facts"):
            items = overlay.get(bucket)
            if isinstance(items, list):
                overlay[bucket] = [
                    item
                    for item in items
                    if not (
                        isinstance(item, dict)
                        and target_branch
                        and str(item.get("branch_id") or "") == target_branch
                    )
                ]
        runtime_nodes = overlay.get("dynamic_nodes")
        if isinstance(runtime_nodes, list):
            kept_nodes: list[Any] = []
            for item in runtime_nodes:
                if (
                    isinstance(item, dict)
                    and target_branch
                    and str((item.get("dynamic") or {}).get("branch_id") or "")
                    == target_branch
                ):
                    removed_node_ids.add(str(item.get("id") or ""))
                else:
                    kept_nodes.append(item)
            overlay["dynamic_nodes"] = kept_nodes
        links_map = overlay.get("links")
        if isinstance(links_map, dict) and removed_node_ids:
            cleaned_links: dict[str, Any] = {}
            for source_id, links in links_map.items():
                if str(source_id) in removed_node_ids:
                    continue
                cleaned_links[str(source_id)] = [
                    link
                    for link in (links or [])
                    if not (
                        isinstance(link, dict)
                        and str(link.get("to") or "") in removed_node_ids
                    )
                ]
            overlay["links"] = cleaned_links
    created = data.get("dynamic_nodes_created")
    if isinstance(created, list) and removed_node_ids:
        data["dynamic_nodes_created"] = [
            item for item in created if str(item) not in removed_node_ids
        ]
    return data

_CONTRADICTION_MARKERS = (
    "并非",
    "不是",
    "没有",
    "从未",
    "不属实",
    "是假的",
    "被伪造",
    "并不存在",
    "是伪造的",
)
_FACT_CLAIM_SUFFIXES = (
    "是假的",
    "不属实",
    "被伪造",
    "并不存在",
    "是伪造的",
    "不是真的",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in str(value or ""))
    return cleaned.strip("_")[:40] or "node"


def _txt(value: Any) -> str:
    return str(value or "").strip()


def normalize_branch_mode(value: Any) -> str:
    mode = str(value or "").strip().lower()
    if mode in NEW_MAINLINE_MODES:
        return mode
    return BRANCH_MODE_RETURN


def branch_role_for_mode(mode: Any) -> str:
    if normalize_branch_mode(mode) in NEW_MAINLINE_MODES:
        return BRANCH_MODE_NEW_MAINLINE_ROLE
    return BRANCH_MODE_SIDE_SCENE_ROLE


def ensure_branch_state(state: dict[str, Any]) -> dict[str, Any]:
    store = state.get("dynamic_branch")
    if not isinstance(store, dict):
        store = {}
        state["dynamic_branch"] = store
    store.setdefault("schema_version", BRANCH_SCHEMA_VERSION)
    store.setdefault("active", None)
    store.setdefault("history", [])
    store.setdefault("suspended", [])
    store.setdefault("count", 0)
    if not isinstance(store.get("suspended"), list):
        store["suspended"] = []
    if not isinstance(store.get("history"), list):
        store["history"] = []
    return store


def allocate_branch_id(state: dict[str, Any], source_node_id: str) -> str:
    store = ensure_branch_state(state)
    store["count"] = int(store.get("count") or 0) + 1
    return f"branch__{_slug(source_node_id)}__{store['count']}"


def active_branch(state: dict[str, Any] | None) -> dict[str, Any] | None:
    data = state if isinstance(state, dict) else {}
    store = data.get("dynamic_branch")
    if not isinstance(store, dict):
        return None
    active = store.get("active")
    return active if isinstance(active, dict) and active.get("branch_id") else None


def branch_room_count(state: dict[str, Any] | None) -> int:
    data = state if isinstance(state, dict) else {}
    store = data.get("dynamic_branch")
    return int(store.get("count") or 0) if isinstance(store, dict) else 0


def snapshot_pre_fork_state(state: dict[str, Any]) -> dict[str, Any]:
    """记录进入新走向前的关键状态，用于未产生不可逆结果前的有限回滚。"""
    return {
        "present": [key for key in PRE_FORK_STATE_KEYS if key in state],
        "values": {
            key: copy.deepcopy(state.get(key))
            for key in PRE_FORK_STATE_KEYS
            if key in state
        },
        "captured_at": _now_iso(),
    }


def archive_mainline_path(
    run_sheet: dict[str, Any] | None,
    anchor_node_id: str,
    first_target: str = "",
    *,
    max_nodes: int = 40,
) -> list[dict[str, Any]]:
    """归档原主线在分叉点之后尚未走完的非运行期节点（保留 ID/标题/摘要/拓扑）。"""
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    nodes = [
        node
        for node in (sheet.get("key_nodes") or [])
        if isinstance(node, dict) and node.get("id")
    ]
    by_id = {str(node.get("id")): node for node in nodes}
    excluded_kinds = {"dynamic", "recovery"}
    anchor = by_id.get(str(anchor_node_id))
    if anchor is None:
        return []
    start_targets: list[str] = []
    if first_target and first_target != anchor_node_id:
        start_targets.append(str(first_target))
    else:
        for link in anchor.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = str(link.get("to") or "")
            target_node = by_id.get(target)
            if (
                target
                and target_node is not None
                and str(target_node.get("kind") or "") not in excluded_kinds
            ):
                if target not in start_targets:
                    start_targets.append(target)
    archived: list[dict[str, Any]] = []
    visited: set[str] = set()
    queue = list(start_targets)
    while queue and len(archived) < max_nodes:
        node_id = queue.pop(0)
        if not node_id or node_id in visited:
            continue
        visited.add(node_id)
        node = by_id.get(node_id)
        if node is None:
            continue
        kind = str(node.get("kind") or "")
        if kind in excluded_kinds:
            continue
        archived.append(
            {
                "id": node_id,
                "title": _txt(node.get("title")),
                "summary": _txt(node.get("summary"))[:200],
                "kind": kind or "mainline",
                "links": [
                    str(link.get("to") or "")
                    for link in (node.get("links") or [])
                    if isinstance(link, dict) and str(link.get("to") or "")
                ][:8],
            }
        )
        for link in node.get("links") or []:
            if not isinstance(link, dict):
                continue
            target = str(link.get("to") or "")
            if target and target not in visited:
                queue.append(target)
    return archived


def start_or_extend_branch(
    state: dict[str, Any],
    *,
    branch_id: str,
    anchor_node_id: str,
    return_to: str,
    source_node_id: str,
    node_ids: list[str],
    node_titles: list[str],
    player_action: str = "",
    depth: int = 1,
    max_nodes: int = 3,
    max_turns: int = 5,
    tokens_used: int = 0,
    mode: str = BRANCH_MODE_RETURN,
    role: str = "",
    archived_path: list[dict[str, Any]] | None = None,
    archived_from_node_id: str = "",
    pre_fork_state: dict[str, Any] | None = None,
    temp_state_snapshot: dict[str, Any] | None = None,
    chain_id: str = "",
    parent_branch_id: str = "",
) -> dict[str, Any]:
    """开启新分支，或在现有分支内追加后续节点（受深度/节点/回合上限约束）。"""
    store = ensure_branch_state(state)
    active = active_branch(state)
    clean_ids = [str(item) for item in node_ids if item]
    clean_titles = [str(item) for item in node_titles if item]
    if active is not None:
        existing = [str(item) for item in (active.get("node_ids") or [])]
        for item in clean_ids:
            if item not in existing:
                existing.append(item)
        cap = max(1, int(active.get("max_nodes") or max_nodes or 1))
        active["node_ids"] = existing[:cap]
        active["node_titles"] = [
            *list(active.get("node_titles") or []),
            *clean_titles,
        ][:cap]
        active["depth"] = max(int(active.get("depth") or 1), int(depth or 1))
        active["tokens_used"] = int(active.get("tokens_used") or 0) + max(
            0, int(tokens_used or 0)
        )
        active["updated_at"] = _now_iso()
        return active
    normalized_mode = normalize_branch_mode(mode)
    record = {
        "branch_id": str(branch_id),
        "schema_version": BRANCH_SCHEMA_VERSION,
        "status": "active",
        "mode": normalized_mode,
        "role": str(role or branch_role_for_mode(normalized_mode)),
        "anchor_node_id": str(anchor_node_id),
        "return_to": str(return_to),
        "source_node_id": str(source_node_id),
        "node_ids": clean_ids[: max(0, int(max_nodes))],
        "node_titles": clean_titles[: max(0, int(max_nodes))],
        "player_action": str(player_action or "")[:240],
        "depth": max(1, int(depth or 1)),
        "max_nodes": max(1, int(max_nodes or 1)),
        "max_turns": max(1, int(max_turns or 1)),
        "turns": 0,
        "continuations": 0,
        "tokens_used": max(0, int(tokens_used or 0)),
        "started_at": _now_iso(),
        "updated_at": _now_iso(),
        "return_summary": "",
        "archived_path": copy.deepcopy(list(archived_path or [])),
        "archived_from_node_id": str(archived_from_node_id or ""),
        "pre_fork_state": copy.deepcopy(pre_fork_state or {}),
        "temp_state_snapshot": copy.deepcopy(temp_state_snapshot or {}),
        "branch_facts": [],
        "ending_id": "",
        "chain_id": str(chain_id or ""),
        "parent_branch_id": str(parent_branch_id or ""),
    }
    store["active"] = record
    return record


def extend_branch_nodes(
    state: dict[str, Any],
    *,
    node_ids: list[str],
    node_titles: list[str],
    tokens_used: int = 0,
) -> dict[str, Any] | None:
    """新走向按需续写：追加一段节点并累计续写次数与 Token 用量。"""
    active = active_branch(state)
    if active is None:
        return None
    cap = max(1, int(active.get("max_nodes") or 3))
    existing = [str(item) for item in (active.get("node_ids") or [])]
    titles = list(active.get("node_titles") or [])
    for node_id, title in zip(node_ids, node_titles):
        node_id = str(node_id or "")
        if not node_id or node_id in existing or len(existing) >= cap:
            continue
        existing.append(node_id)
        titles.append(str(title or ""))
    active["node_ids"] = existing
    active["node_titles"] = titles[:cap]
    active["continuations"] = int(active.get("continuations") or 0) + 1
    active["tokens_used"] = int(active.get("tokens_used") or 0) + max(
        0, int(tokens_used or 0)
    )
    active["updated_at"] = _now_iso()
    return active


def record_branch_turn(
    state: dict[str, Any], node_id: str, action: str = ""
) -> dict[str, Any] | None:
    active = active_branch(state)
    if active is None or str(node_id) not in set(active.get("node_ids") or []):
        return None
    active["turns"] = int(active.get("turns") or 0) + 1
    active["updated_at"] = _now_iso()
    turns_log = list(active.get("turn_log") or [])
    turns_log.append({"node_id": str(node_id), "action": str(action or "")[:120]})
    active["turn_log"] = turns_log[-20:]
    return active


def record_branch_fact(
    state: dict[str, Any], fact: dict[str, Any]
) -> dict[str, Any] | None:
    """记录已授权的新走向事实/线索/证物（带分支来源，可审计）。"""
    active = active_branch(state)
    if active is None or not isinstance(fact, dict) or not fact.get("id"):
        return None
    facts = [
        copy.deepcopy(item)
        for item in (active.get("branch_facts") or [])
        if isinstance(item, dict)
    ]
    if not any(str(item.get("id") or "") == str(fact.get("id")) for item in facts):
        facts.append(copy.deepcopy(fact))
    active["branch_facts"] = facts
    active["updated_at"] = _now_iso()
    return active


def mark_branch_fact_discovered(
    state: dict[str, Any], fact_id: str
) -> dict[str, Any] | None:
    active = active_branch(state)
    if active is None:
        return None
    for item in active.get("branch_facts") or []:
        if isinstance(item, dict) and str(item.get("id") or "") == str(fact_id):
            item["discovered"] = True
            item["discovered_at"] = _now_iso()
    return active


def set_branch_ending(state: dict[str, Any], ending_id: str) -> dict[str, Any] | None:
    active = active_branch(state)
    if active is None:
        return None
    active["ending_id"] = str(ending_id or "")
    active["updated_at"] = _now_iso()
    return active


def fork_rollback_status(state: dict[str, Any]) -> tuple[bool, str]:
    """有限回滚判断：仅在未产生不可逆结果（新事实/结局/本局收束）前可用。"""
    active = active_branch(state)
    if active is None:
        return False, "当前没有进行中的动态分支"
    if normalize_branch_mode(active.get("mode")) not in NEW_MAINLINE_MODES:
        return False, "仅新走向支持回滚"
    if active.get("ending_id"):
        return False, "新走向已经收束为结局，无法回滚"
    discovered = [
        item
        for item in (active.get("branch_facts") or [])
        if isinstance(item, dict) and item.get("discovered")
    ]
    if discovered:
        return False, "新走向已获得分支线索/证据，产生不可逆结果，无法回滚"
    if state.get("ending_id"):
        return False, "本局已经收束，无法回滚"
    return True, ""


def suspend_active_branch(
    state: dict[str, Any],
) -> dict[str, Any] | None:
    """嵌套新走向：把当前 active 分支挂起，等待子链回滚时恢复。"""
    store = ensure_branch_state(state)
    active = active_branch(state)
    if active is None:
        return None
    suspended = [
        item for item in (store.get("suspended") or []) if isinstance(item, dict)
    ]
    suspended.append(copy.deepcopy(active))
    store["suspended"] = suspended[-10:]
    store["active"] = None
    return active


def rollback_branch(
    state: dict[str, Any], *, reason: str = ""
) -> dict[str, Any] | None:
    """有限回滚：恢复进入新走向前的关键状态，分支记录保留为只读历史。"""
    store = ensure_branch_state(state)
    active = active_branch(state)
    if active is None:
        return None
    finished = copy.deepcopy(active)
    finished["status"] = "rolled_back"
    finished["summary"] = str(
        reason
        or f"玩家在产生不可逆结果前回滚，恢复原主线方向（共经历 {int(active.get('turns') or 0)} 回合）。"
    )[:500]
    finished["returned_to"] = str(active.get("anchor_node_id") or "")
    finished["finished_at"] = _now_iso()
    finished["updated_at"] = finished["finished_at"]
    pre = active.get("pre_fork_state") if isinstance(active.get("pre_fork_state"), dict) else {}
    present = set(pre.get("present") or [])
    values = pre.get("values") if isinstance(pre.get("values"), dict) else {}
    if present or values:
        for key in PRE_FORK_STATE_KEYS:
            if key in present and key in values:
                state[key] = copy.deepcopy(values[key])
            elif key not in present:
                state.pop(key, None)
    if normalize_branch_mode(active.get("mode")) == BRANCH_MODE_RETURN:
        restore_temp_branch_state(
            state,
            active.get("temp_state_snapshot")
            if isinstance(active.get("temp_state_snapshot"), dict)
            else {},
            branch_id=str(active.get("branch_id") or ""),
        )
    overlay = state.get("session_overlay")
    if isinstance(overlay, dict):
        branch_id = str(active.get("branch_id") or "")
        for bucket in ("clues", "branch_facts"):
            items = overlay.get(bucket)
            if isinstance(items, list):
                overlay[bucket] = [
                    item
                    for item in items
                    if not (
                        isinstance(item, dict)
                        and str(item.get("branch_id") or "") == branch_id
                    )
                ]
        removed_node_ids: set[str] = set()
        runtime_nodes = overlay.get("dynamic_nodes")
        if isinstance(runtime_nodes, list):
            kept_nodes: list[Any] = []
            for item in runtime_nodes:
                if (
                    isinstance(item, dict)
                    and str((item.get("dynamic") or {}).get("branch_id") or "")
                    == branch_id
                ):
                    removed_node_ids.add(str(item.get("id") or ""))
                else:
                    kept_nodes.append(item)
            overlay["dynamic_nodes"] = kept_nodes
        links_map = overlay.get("links")
        if isinstance(links_map, dict) and removed_node_ids:
            cleaned_links: dict[str, Any] = {}
            for source_id, links in links_map.items():
                source_node = next(
                    (
                        item
                        for item in (overlay.get("dynamic_nodes") or [])
                        if isinstance(item, dict)
                        and str(item.get("id") or "") == str(source_id)
                    ),
                    None,
                )
                if source_node is not None and str(source_id) in removed_node_ids:
                    continue
                cleaned_links[str(source_id)] = [
                    link
                    for link in (links or [])
                    if not (
                        isinstance(link, dict)
                        and str(link.get("to") or "") in removed_node_ids
                    )
                ]
            overlay["links"] = cleaned_links
        created = state.get("dynamic_nodes_created")
        if isinstance(created, list) and removed_node_ids:
            state["dynamic_nodes_created"] = [
                item for item in created if str(item) not in removed_node_ids
            ]
    history = [
        item for item in (store.get("history") or []) if isinstance(item, dict)
    ]
    history.append(finished)
    store["history"] = history[-20:]
    # 嵌套新走向回滚：恢复被挂起的父分支为 active。
    suspended = [
        item for item in (store.get("suspended") or []) if isinstance(item, dict)
    ]
    parent_active = suspended.pop() if suspended else None
    store["suspended"] = suspended
    if isinstance(parent_active, dict) and parent_active.get("branch_id"):
        parent_active["status"] = "active"
        parent_active["updated_at"] = _now_iso()
        store["active"] = parent_active
        parent_chain_id = str(parent_active.get("chain_id") or "")
        chains = (state.get("story_chains") or {}).get("chains")
        if parent_chain_id and isinstance(chains, dict):
            parent_chain = chains.get(parent_chain_id)
            if isinstance(parent_chain, dict):
                parent_chain["status"] = "active"
                parent_chain["updated_at"] = _now_iso()
        finished["rolled_back_to_branch_id"] = str(
            parent_active.get("branch_id") or ""
        )
    else:
        store["active"] = None
    return finished


def build_branch_summary(record: dict[str, Any]) -> str:
    titles = [str(item) for item in (record.get("node_titles") or []) if item]
    turns = int(record.get("turns") or 0)
    action = str(record.get("player_action") or "").strip()
    parts = []
    if action:
        parts.append(f"起因：{action[:80]}")
    if titles:
        parts.append("经过：" + " → ".join(titles[:5]))
    mode = normalize_branch_mode(record.get("mode"))
    if mode in NEW_MAINLINE_MODES:
        parts.append(f"新走向共经历 {max(1, turns)} 个回合并收束")
    else:
        parts.append(f"共经历 {max(1, turns)} 个分支回合后回到主线")
    return "；".join(parts) + "。"


def finish_branch(
    state: dict[str, Any],
    *,
    reason: str = "returned",
    summary: str = "",
    next_node_id: str = "",
) -> dict[str, Any] | None:
    store = ensure_branch_state(state)
    active = active_branch(state)
    if active is None:
        return None
    finished = copy.deepcopy(active)
    finished["status"] = "returned" if reason == "returned" else str(reason)
    finished["summary"] = str(summary or build_branch_summary(active))[:500]
    finished["returned_to"] = str(next_node_id or active.get("return_to") or "")
    finished["finished_at"] = _now_iso()
    finished["updated_at"] = finished["finished_at"]
    history = [item for item in (store.get("history") or []) if isinstance(item, dict)]
    history.append(finished)
    store["history"] = history[-20:]
    store["active"] = None
    return finished


def branch_context_payload(state: dict[str, Any] | None) -> dict[str, Any]:
    """给主持人上下文的精简分支状态：当前分支进度 + 最近返回摘要。"""
    data = state if isinstance(state, dict) else {}
    active = active_branch(data)
    store = data.get("dynamic_branch") if isinstance(data.get("dynamic_branch"), dict) else {}
    recent = [
        {
            "branch_id": str(item.get("branch_id") or ""),
            "mode": normalize_branch_mode(item.get("mode")),
            "role": str(item.get("role") or ""),
            "status": str(item.get("status") or ""),
            "summary": str(item.get("summary") or "")[:300],
            "returned_to": str(item.get("returned_to") or ""),
            "ending_id": str(item.get("ending_id") or ""),
        }
        for item in (store.get("history") or [])[-3:]
        if isinstance(item, dict)
    ]
    if active is None:
        return {"active": None, "recent": recent}
    node_ids = list(active.get("node_ids") or [])
    mode = normalize_branch_mode(active.get("mode"))
    can_rollback, rollback_reason = fork_rollback_status(data)
    facts = [
        {
            "id": str(item.get("id") or ""),
            "kind": str(item.get("kind") or "clue"),
            "title": str(item.get("title") or "")[:60],
            "text": str(item.get("text") or "")[:160],
            "source_node_id": str(item.get("source_node_id") or ""),
            "discovered": bool(item.get("discovered")),
        }
        for item in (active.get("branch_facts") or [])
        if isinstance(item, dict)
    ]
    return {
        "active": {
            "branch_id": str(active.get("branch_id") or ""),
            "mode": mode,
            "role": str(active.get("role") or branch_role_for_mode(mode)),
            "anchor_node_id": str(active.get("anchor_node_id") or ""),
            "return_to": str(active.get("return_to") or ""),
            "depth": int(active.get("depth") or 1),
            "node_ids": node_ids,
            "node_titles": list(active.get("node_titles") or []),
            "turns": int(active.get("turns") or 0),
            "turns_remaining": max(
                0,
                int(active.get("max_turns") or 0) - int(active.get("turns") or 0),
            ),
            "continuations": int(active.get("continuations") or 0),
            "tokens_used": int(active.get("tokens_used") or 0),
            "player_action": str(active.get("player_action") or "")[:160],
            "branch_facts": facts,
            "archived_count": len(active.get("archived_path") or []),
            "can_rollback": can_rollback,
            "rollback_blocked_reason": rollback_reason,
            "ending_id": str(active.get("ending_id") or ""),
        },
        "recent": recent,
    }


def branch_view_payload(state: dict[str, Any] | None) -> dict[str, Any]:
    """给玩家前端的动态分支视图：隐藏未走原线归档内容与未发现分支事实全文。"""
    data = state if isinstance(state, dict) else {}
    active = active_branch(data)
    store = data.get("dynamic_branch") if isinstance(data.get("dynamic_branch"), dict) else {}
    recent = []
    for item in (store.get("history") or [])[-5:]:
        if not isinstance(item, dict):
            continue
        archived = item.get("archived_path") if isinstance(item.get("archived_path"), list) else []
        recent.append(
            {
                "branch_id": str(item.get("branch_id") or ""),
                "mode": normalize_branch_mode(item.get("mode")),
                "role": str(item.get("role") or ""),
                "status": str(item.get("status") or ""),
                "summary": str(item.get("summary") or "")[:300],
                "returned_to": str(item.get("returned_to") or ""),
                "ending_id": str(item.get("ending_id") or ""),
                "archived_titles": [
                    str(node.get("title") or "")
                    for node in archived[:10]
                    if isinstance(node, dict)
                ],
                "finished_at": str(item.get("finished_at") or ""),
            }
        )
    if active is None:
        return {
            "schema_version": "dynamic_branch_view.v1",
            "active": None,
            "recent": recent,
        }
    mode = normalize_branch_mode(active.get("mode"))
    can_rollback, rollback_reason = fork_rollback_status(data)
    facts = [
        {
            "id": str(item.get("id") or ""),
            "kind": str(item.get("kind") or "clue"),
            "title": str(item.get("title") or "")[:60],
            "text": str(item.get("text") or "")[:200],
            "source_node_id": str(item.get("source_node_id") or ""),
            "discovered": bool(item.get("discovered")),
        }
        for item in (active.get("branch_facts") or [])
        if isinstance(item, dict)
    ]
    return {
        "schema_version": "dynamic_branch_view.v1",
        "active": {
            "branch_id": str(active.get("branch_id") or ""),
            "mode": mode,
            "role": str(active.get("role") or branch_role_for_mode(mode)),
            "status": str(active.get("status") or "active"),
            "anchor_node_id": str(active.get("anchor_node_id") or ""),
            "node_ids": list(active.get("node_ids") or []),
            "node_titles": list(active.get("node_titles") or []),
            "current_node_id": str(data.get("current_node_id") or ""),
            "turns": int(active.get("turns") or 0),
            "turns_remaining": max(
                0,
                int(active.get("max_turns") or 0) - int(active.get("turns") or 0),
            ),
            "continuations": int(active.get("continuations") or 0),
            "tokens_used": int(active.get("tokens_used") or 0),
            "branch_facts": [
                item for item in facts if item.get("discovered")
            ],
            "new_facts_pending": len(
                [item for item in facts if not item.get("discovered")]
            ),
            "archived_count": len(active.get("archived_path") or []),
            "can_continue": mode in NEW_MAINLINE_MODES,
            "can_end": mode in NEW_MAINLINE_MODES,
            "can_rollback": can_rollback,
            "rollback_blocked_reason": rollback_reason,
            "ending_id": str(active.get("ending_id") or ""),
            "player_action": str(active.get("player_action") or "")[:160],
        },
        "recent": recent,
    }


def shared_substring_length(left: Any, right: Any) -> int:
    a = _txt(left)
    b = _txt(right)
    if not a or not b:
        return 0
    best = 0
    previous = [0] * (len(b) + 1)
    for ch_a in a:
        current = [0] * (len(b) + 1)
        for index, ch_b in enumerate(b, start=1):
            if ch_a == ch_b:
                current[index] = previous[index - 1] + 1
                if current[index] > best:
                    best = current[index]
        previous = current
    return best


def branch_fact_contradiction(
    text: str, case_facts: dict[str, Any] | None
) -> str:
    """确定性快速校验：显式判断分支事实是否直接否定既有核心事实值。

    仅用于拦截最明显的矛盾表述；更细的语义一致性由评测 LLM rubric 兜底，
    不取代 LLM 的语义判断。
    """
    value_text = _txt(text)
    if not value_text:
        return ""
    facts = case_facts if isinstance(case_facts, dict) else {}
    for raw_value in facts.values():
        if isinstance(raw_value, (list, tuple, set)):
            values = [_txt(item) for item in raw_value]
        elif isinstance(raw_value, dict):
            values = [_txt(item) for item in raw_value.values()]
        else:
            values = [_txt(raw_value)]
        for value in values:
            if len(value) < 2 or value not in value_text:
                continue
            for marker in _CONTRADICTION_MARKERS:
                if f"{marker}{value}" in value_text or f"{value}{marker}" in value_text:
                    return f"分支事实直接否定了核心事实值：{value}"
            for suffix in _FACT_CLAIM_SUFFIXES:
                if f"{value}{suffix}" in value_text:
                    return f"分支事实直接否定了核心事实值：{value}"
    return ""


def _secret_terms(run_sheet: dict[str, Any] | None) -> list[str]:
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    terms: list[str] = []
    gm_truth = _txt(sheet.get("gm_truth"))
    if len(gm_truth) >= 12:
        terms.append(gm_truth)
    for npc in sheet.get("npcs") or []:
        if not isinstance(npc, dict):
            continue
        secret = _txt(npc.get("secret"))
        if len(secret) >= 12:
            terms.append(secret)
    for ending in sheet.get("endings") or []:
        if not isinstance(ending, dict):
            continue
        for field in ("hidden_summary", "secret", "epilogue"):
            value = _txt(ending.get(field))
            if len(value) >= 12:
                terms.append(value)
    return terms


def authorize_branch_facts(
    proposals: list[dict[str, Any]] | None,
    *,
    branch_id: str,
    source_node_id: str,
    branch_node_ids: list[str] | None,
    run_sheet: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    max_facts: int = 3,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把动态分支 Agent 提议的新事实/线索/证物转为受控授权记录。

    规则（服务端强制）：
    - 必须带分支来源：服务端统一写入 origin="branch"、branch_id、source_node_id；
    - 只允许新增，不允许覆盖既有 case_facts / 线索 / 结局 ID；
    - 不得与 GM 隐藏真相/NPC 秘密长片段重合（防泄密）；
    - 不得直接否定既有核心事实值，不得重复既有线索文本。
    """
    sheet = run_sheet if isinstance(run_sheet, dict) else {}
    node_ids = {str(item) for item in (branch_node_ids or []) if item}
    active_for_nodes = active_branch(state)
    existing_clue_ids: set[str] = {
        _txt(clue.get("id"))
        for clue in (sheet.get("clues") or [])
        if isinstance(clue, dict) and _txt(clue.get("id"))
    }
    existing_texts: set[str] = {
        _txt(clue.get("text"))
        for clue in (sheet.get("clues") or [])
        if isinstance(clue, dict) and _txt(clue.get("text"))
    }
    overlay = (
        state.get("session_overlay")
        if isinstance(state, dict) and isinstance(state.get("session_overlay"), dict)
        else {}
    )
    for clue in overlay.get("clues") or []:
        if isinstance(clue, dict):
            if _txt(clue.get("id")):
                existing_clue_ids.add(_txt(clue.get("id")))
            if _txt(clue.get("text")):
                existing_texts.add(_txt(clue.get("text")))
    active = active_branch(state)
    if active is not None:
        for item in active.get("branch_facts") or []:
            if isinstance(item, dict):
                if _txt(item.get("id")):
                    existing_clue_ids.add(_txt(item.get("id")))
                if _txt(item.get("text")):
                    existing_texts.add(_txt(item.get("text")))
    secrets = _secret_terms(sheet)
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    seq = 0
    for raw in (proposals or [])[: max(0, int(max_facts or 0))]:
        item = raw if isinstance(raw, dict) else {"text": _txt(raw)}
        kind = _txt(item.get("kind")).lower()
        if kind not in BRANCH_FACT_KINDS:
            kind = "clue"
        text = _txt(item.get("text"))[:200]
        title = (_txt(item.get("title")) or text[:24])[:60]
        source = _txt(item.get("source"))[:120]
        if len(text) < 4:
            rejected.append({"reason": "invalid_text", "title": title})
            continue
        if item.get("contradicts") or item.get("overrides_fact") or item.get("overrides_core_fact"):
            rejected.append({"reason": "fact_contradiction", "title": title})
            continue
        contradiction = branch_fact_contradiction(text, sheet.get("case_facts"))
        if contradiction:
            rejected.append(
                {
                    "reason": "fact_contradiction",
                    "title": title,
                    "detail": contradiction,
                }
            )
            continue
        leaked = False
        for term in secrets:
            if shared_substring_length(text, term) >= 12:
                leaked = True
                break
        if leaked:
            rejected.append({"reason": "secret_leak", "title": title})
            continue
        if text in existing_texts:
            rejected.append({"reason": "duplicate", "title": title})
            continue
        known_nodes = set(node_ids)
        if active_for_nodes is not None:
            known_nodes.update(
                str(item) for item in (active_for_nodes.get("node_ids") or []) if item
            )
            if active_for_nodes.get("anchor_node_id"):
                known_nodes.add(str(active_for_nodes.get("anchor_node_id")))
        if known_nodes and source_node_id not in known_nodes:
            rejected.append({"reason": "unauthorized_source", "title": title})
            continue
        seq += 1
        fact_id = f"branch_{kind}__{_slug(branch_id)}__{seq}"
        while fact_id in existing_clue_ids:
            seq += 1
            fact_id = f"branch_{kind}__{_slug(branch_id)}__{seq}"
        existing_clue_ids.add(fact_id)
        existing_texts.add(text)
        accepted.append(
            {
                "id": fact_id,
                "kind": kind,
                "origin": "branch",
                "branch_id": str(branch_id),
                "source_node_id": str(source_node_id),
                "title": title,
                "text": text,
                "source": source,
                "visibility": "public",
                "discovered": False,
            }
        )
    return accepted, rejected
