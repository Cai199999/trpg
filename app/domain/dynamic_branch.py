"""运行期动态分支状态：挂起主线、记录分支节点与返回摘要，可回放可审计。

状态放在房间 state_json 的 ``dynamic_branch``：
- ``active``：当前进行中的分支（含锚点、返回目标、节点列表、已用回合、深度）；
- ``history``：已完成分支的摘要（供主线恢复上下文与审计）；
- ``count``：本房间已进入过的分支数（受 story_dynamic_branch_max_rooms 限制）。
分支节点仍通过 session_overlay 作为 dynamic 节点落库，不修改生成期正史。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

BRANCH_SCHEMA_VERSION = "dynamic_branch.v1"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() else "_" for ch in str(value or ""))
    return cleaned.strip("_")[:40] or "node"


def ensure_branch_state(state: dict[str, Any]) -> dict[str, Any]:
    store = state.get("dynamic_branch")
    if not isinstance(store, dict):
        store = {}
        state["dynamic_branch"] = store
    store.setdefault("schema_version", BRANCH_SCHEMA_VERSION)
    store.setdefault("active", None)
    store.setdefault("history", [])
    store.setdefault("count", 0)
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
) -> dict[str, Any]:
    """开启新分支，或在现有分支内追加后续节点（受深度/节点/回合上限约束）。"""
    store = ensure_branch_state(state)
    active = active_branch(state)
    clean_ids = [str(item) for item in node_ids if item]
    clean_titles = [str(item) for item in node_titles if item]
    if active is not None:
        existing = [str(item) for item in (active.get("node_ids") or [])]
        for node_id in clean_ids:
            if node_id not in existing:
                existing.append(node_id)
        active["node_ids"] = existing[:max(0, int(max_nodes))]
        active["node_titles"] = [
            *list(active.get("node_titles") or []),
            *clean_titles,
        ][: max(0, int(max_nodes))]
        active["depth"] = max(int(active.get("depth") or 1), int(depth or 1))
        active["tokens_used"] = int(active.get("tokens_used") or 0) + max(
            0, int(tokens_used or 0)
        )
        active["updated_at"] = _now_iso()
        return active
    record = {
        "branch_id": str(branch_id),
        "schema_version": BRANCH_SCHEMA_VERSION,
        "status": "active",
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
        "tokens_used": max(0, int(tokens_used or 0)),
        "started_at": _now_iso(),
        "updated_at": _now_iso(),
        "return_summary": "",
    }
    store["active"] = record
    return record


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


def build_branch_summary(record: dict[str, Any]) -> str:
    titles = [str(item) for item in (record.get("node_titles") or []) if item]
    turns = int(record.get("turns") or 0)
    action = str(record.get("player_action") or "").strip()
    parts = []
    if action:
        parts.append(f"起因：{action[:80]}")
    if titles:
        parts.append("经过：" + " → ".join(titles[:5]))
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
            "status": str(item.get("status") or ""),
            "summary": str(item.get("summary") or "")[:300],
            "returned_to": str(item.get("returned_to") or ""),
        }
        for item in (store.get("history") or [])[-3:]
        if isinstance(item, dict)
    ]
    if active is None:
        return {"active": None, "recent": recent}
    node_ids = list(active.get("node_ids") or [])
    return {
        "active": {
            "branch_id": str(active.get("branch_id") or ""),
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
            "tokens_used": int(active.get("tokens_used") or 0),
            "player_action": str(active.get("player_action") or "")[:160],
        },
        "recent": recent,
    }
