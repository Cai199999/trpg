"""v4 Phase D3：显式伏笔记录在运行期的状态流转与超期预警。"""

from __future__ import annotations

import copy
from typing import Any

ACTIVE_STATUSES = {"planned", "planted", "building", "overdue"}


def _txt(value: Any, default: str = "") -> str:
    text = str(value or "").strip()
    return text or default


def _records(story: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        item
        for item in (story.get("foreshadowing_records") or [])
        if isinstance(item, dict) and item.get("id")
    ]


def _node_order(story: dict[str, Any]) -> dict[str, int]:
    order: dict[str, int] = {}
    for index, node in enumerate(story.get("key_nodes") or []):
        if isinstance(node, dict) and node.get("id"):
            order[_txt(node.get("id"))] = index
    return order


def _entry(state: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    states = state.setdefault("foreshadow_states", {})
    fid = _txt(record.get("id"))
    current = states.get(fid)
    if isinstance(current, dict):
        return current
    entry = {
        "foreshadow_id": fid,
        "status": _txt(record.get("status"), "planned"),
        "plant_count": int(record.get("plant_count", 0) or 0),
        "advance_count": int(record.get("advance_count", 0) or 0),
        "payoff_count": int(record.get("payoff_count", 0) or 0),
        "last_node_id": "",
        "last_op": "",
        "deferred_reason": "",
    }
    states[fid] = entry
    return entry


def foreshadow_ready_to_pay(record: dict[str, Any], state: dict[str, Any]) -> tuple[bool, str]:
    """显式伏笔回收条件：关联结论/线索至少成立一项；无关联则视为可回收。"""
    conclusions = set((state.get("conclusions") or {}).keys())
    linked_conclusions = [str(item) for item in (record.get("linked_conclusions") or [])]
    if linked_conclusions:
        if any(item in conclusions for item in linked_conclusions):
            return True, ""
        return False, "linked_conclusion_missing"
    linked_clues = [str(item) for item in (record.get("linked_clues") or [])]
    if linked_clues:
        known = set(state.get("clues") or [])
        if any(item in known for item in linked_clues):
            return True, ""
        return False, "linked_clue_missing"
    return True, ""


def apply_foreshadow_ops(
    story: dict[str, Any], state: dict[str, Any], node_id: str
) -> list[dict[str, Any]]:
    """在节点结算时应用该节点的伏笔操作，返回待写事件描述列表。"""
    node = next(
        (
            item
            for item in story.get("key_nodes") or []
            if isinstance(item, dict) and _txt(item.get("id")) == node_id
        ),
        None,
    )
    if node is None:
        return []
    card = node.get("scene_card") if isinstance(node.get("scene_card"), dict) else {}
    ops = card.get("foreshadow_ops")
    if not isinstance(ops, list) or not ops:
        ops = []
        for item in story.get("foreshadowing_plan") or []:
            if isinstance(item, dict) and _txt(item.get("node_id")) == node_id:
                ops.extend(item.get("ops") or [])
    records = {_txt(item.get("id")): item for item in _records(story)}
    events: list[dict[str, Any]] = []
    for op in ops:
        if not isinstance(op, dict):
            continue
        fid = _txt(op.get("foreshadow_id"))
        op_name = _txt(op.get("op"))
        record = records.get(fid)
        if record is None or op_name not in {"plant", "advance", "reveal", "drop"}:
            continue
        entry = _entry(state, record)
        before = entry["status"]
        reason = ""
        if op_name == "plant":
            if before in {"planned", ""}:
                entry["status"] = "planted"
                entry["plant_count"] = int(entry.get("plant_count", 0) or 0) + 1
        elif op_name == "advance":
            if before in {"planned", "planted", "building", ""}:
                if before == "planned":
                    entry["plant_count"] = int(entry.get("plant_count", 0) or 0) + 1
                entry["status"] = "building"
                entry["advance_count"] = int(entry.get("advance_count", 0) or 0) + 1
        elif op_name == "drop":
            if before not in {"paid", "dropped"}:
                entry["status"] = "dropped"
        elif op_name == "reveal":
            ready, reason = foreshadow_ready_to_pay(record, state)
            if ready:
                entry["status"] = "paid"
                entry["payoff_count"] = int(entry.get("payoff_count", 0) or 0) + 1
            else:
                if entry["status"] in {"planned", ""}:
                    entry["status"] = "planted"
                elif entry["status"] == "planted":
                    entry["status"] = "building"
                entry["deferred_reason"] = reason
        entry["last_node_id"] = node_id
        entry["last_op"] = op_name
        after = entry["status"]
        if after != before or op_name == "reveal":
            event_type = "foreshadow.updated"
            if op_name == "plant" and after == "planted":
                event_type = "foreshadow.planted"
            elif op_name == "reveal" and after == "paid":
                event_type = "foreshadow.paid_off"
            events.append(
                {
                    "type": event_type,
                    "payload": {
                        "foreshadow_id": fid,
                        "node_id": node_id,
                        "op": op_name,
                        "before": before,
                        "after": after,
                        "deferred": bool(reason),
                        "reason": reason,
                    },
                }
            )
    state["foreshadow_states"] = state.get("foreshadow_states") or {}
    return events


def mark_foreshadow_paid_for_conclusions(
    story: dict[str, Any], state: dict[str, Any], conclusion_id: str
) -> list[dict[str, Any]]:
    """形成结论时，把关联该结论的伏笔标记为已回收。"""
    events: list[dict[str, Any]] = []
    for record in _records(story):
        linked = [str(item) for item in (record.get("linked_conclusions") or [])]
        if conclusion_id not in linked:
            continue
        entry = _entry(state, record)
        if entry["status"] in {"paid", "dropped"}:
            continue
        entry["status"] = "paid"
        entry["payoff_count"] = int(entry.get("payoff_count", 0) or 0) + 1
        entry["last_op"] = "reveal"
        entry["deferred_reason"] = ""
        events.append(
            {
                "type": "foreshadow.paid_off",
                "payload": {
                    "foreshadow_id": _txt(record.get("id")),
                    "conclusion_id": conclusion_id,
                    "op": "reveal",
                    "before": "planted",
                    "after": "paid",
                    "reason": "linked_conclusion_formed",
                },
            }
        )
    state["foreshadow_states"] = state.get("foreshadow_states") or {}
    return events


def mark_foreshadow_paid_for_hook(
    story: dict[str, Any], state: dict[str, Any], event_id: str
) -> list[dict[str, Any]]:
    """玩家用 hook_action 处理背景钩子后，把对应伏笔标记为已回收。"""
    events: list[dict[str, Any]] = []
    for record in _records(story):
        rid = _txt(record.get("id"))
        if rid != f"fs_{event_id}" and event_id not in rid:
            continue
        entry = _entry(state, record)
        if entry["status"] in {"paid", "dropped"}:
            continue
        entry["status"] = "paid"
        entry["payoff_count"] = int(entry.get("payoff_count", 0) or 0) + 1
        entry["last_op"] = "reveal"
        entry["deferred_reason"] = ""
        events.append(
            {
                "type": "foreshadow.paid_off",
                "payload": {
                    "foreshadow_id": rid,
                    "hook_event_id": event_id,
                    "op": "reveal",
                    "before": "planted",
                    "after": "paid",
                    "reason": "hook_action_resolved",
                },
            }
        )
    state["foreshadow_states"] = state.get("foreshadow_states") or {}
    return events


def check_foreshadow_overdue(
    story: dict[str, Any], state: dict[str, Any], resolved_node_id: str
) -> list[dict[str, Any]]:
    """当前节点已到/越过预期回收点仍未回收的伏笔，标记 overdue 并返回事件。"""
    order = _node_order(story)
    resolved_index = order.get(resolved_node_id)
    if resolved_index is None:
        return []
    events: list[dict[str, Any]] = []
    for record in _records(story):
        fid = _txt(record.get("id"))
        payoff = _txt(record.get("expected_payoff_node"))
        payoff_index = order.get(payoff)
        if payoff_index is None or resolved_index < payoff_index:
            continue
        entry = _entry(state, record)
        if entry["status"] in {"paid", "dropped"}:
            continue
        # 只有已经埋设但未回收的伏笔才计超期；planned 直接错过视为 overdue 也可追踪。
        if entry["status"] == "overdue":
            continue
        before = entry["status"]
        entry["status"] = "overdue"
        entry["last_node_id"] = resolved_node_id
        entry["deferred_reason"] = entry.get("deferred_reason") or "expected_payoff_passed"
        events.append(
            {
                "type": "foreshadow.overdue",
                "payload": {
                    "foreshadow_id": fid,
                    "node_id": resolved_node_id,
                    "expected_payoff_node": payoff,
                    "before": before,
                    "after": "overdue",
                    "reason": entry["deferred_reason"],
                },
            }
        )
    state["foreshadow_states"] = state.get("foreshadow_states") or {}
    return events


def foreshadow_context_summary(
    story: dict[str, Any], state: dict[str, Any], *, limit: int = 8
) -> list[dict[str, Any]]:
    """给 GM 上下文的未回收伏笔摘要；不暴露 secret 原文。"""
    rows: list[dict[str, Any]] = []
    for record in _records(story):
        entry = _entry(state, record)
        if entry["status"] in {"paid", "dropped"}:
            continue
        rows.append(
            {
                "id": _txt(record.get("id")),
                "content": _txt(record.get("content")),
                "tier": _txt(record.get("tier"), "tactical"),
                "status": entry["status"],
                "expected_payoff_node": _txt(record.get("expected_payoff_node")),
                "deferred_reason": entry.get("deferred_reason") or "",
            }
        )
    return rows[:limit]


def foreshadow_state_report(
    story: dict[str, Any], state: dict[str, Any], events: list[dict[str, Any]]
) -> dict[str, Any]:
    records = _records(story)
    states = state.get("foreshadow_states") if isinstance(state.get("foreshadow_states"), dict) else {}
    counts: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    for record in records:
        fid = _txt(record.get("id"))
        entry = states.get(fid) if isinstance(states.get(fid), dict) else None
        status = _txt(entry.get("status")) if entry else _txt(record.get("status"), "planned")
        counts[status] = counts.get(status, 0) + 1
        rows.append(
            {
                "foreshadow_id": fid,
                "tier": _txt(record.get("tier"), "tactical"),
                "status": status,
                "expected_payoff_node": _txt(record.get("expected_payoff_node")),
                "deferred_reason": _txt((entry or {}).get("deferred_reason")),
            }
        )
    paid = counts.get("paid", 0)
    dropped = counts.get("dropped", 0)
    total = len(records)
    event_counts = {
        key: sum(1 for event in events if event.get("type") == key)
        for key in (
            "foreshadow.planted",
            "foreshadow.updated",
            "foreshadow.paid_off",
            "foreshadow.overdue",
        )
    }
    return {
        "total_records": total,
        "status_counts": counts,
        "paid_count": paid,
        "overdue_count": counts.get("overdue", 0),
        "dropped_count": dropped,
        "unresolved_count": max(0, total - paid - dropped),
        "unresolved_rate": round(max(0, total - paid - dropped) / total, 3) if total else None,
        "event_counts": event_counts,
        "records": rows,
    }
