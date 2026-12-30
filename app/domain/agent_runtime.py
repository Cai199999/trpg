"""Agent Runtime 显式状态机与节点图（P1-1）。

对局行动的 Agent 执行被定义为显式节点图：

    load_context -> plan -> tool_loop -> validate -> narrate -> persist

本模块只做纯状态转换与校验：
- 状态是 JSON 可序列化的类型化结构，带 `schema_version` 与 `state_version`；
- 节点只能按图转移；跳节点、倒序、完成后再转移等非法操作抛出
  `AgentRuntimeTransitionError`；
- 支持失败、取消、中断、短路（拒绝/重复行动等）、重试与恢复的显式状态转换；
- 持久化、checkpoint、重放与超时回收在 `AgentRuntimeService` 中实现。

领域层不依赖数据库与外部服务。
"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from typing import Any

from app.domain.errors import GameError

AGENT_RUNTIME_SCHEMA_VERSION = "agent_runtime.v1"

LOAD_CONTEXT = "load_context"
PLAN = "plan"
TOOL_LOOP = "tool_loop"
VALIDATE = "validate"
NARRATE = "narrate"
PERSIST = "persist"

RUNTIME_NODES: tuple[str, ...] = (
    LOAD_CONTEXT,
    PLAN,
    TOOL_LOOP,
    VALIDATE,
    NARRATE,
    PERSIST,
)
RUNTIME_NODE_INDEX = {node: index for index, node in enumerate(RUNTIME_NODES)}

# 显式节点图：每个节点的合法后继。persist 为终点。
RUNTIME_NODE_GRAPH: dict[str, tuple[str, ...]] = {
    LOAD_CONTEXT: (PLAN,),
    PLAN: (TOOL_LOOP,),
    TOOL_LOOP: (VALIDATE,),
    VALIDATE: (NARRATE,),
    NARRATE: (PERSIST,),
    PERSIST: (),
}

RUNTIME_RUN_STATUSES = frozenset(
    {"running", "completed", "failed", "cancelled", "interrupted"}
)
RUNTIME_NODE_STATUSES = frozenset(
    {"pending", "running", "done", "failed", "cancelled", "interrupted", "skipped"}
)
TERMINAL_RUN_STATUSES = frozenset({"completed", "failed", "cancelled", "interrupted"})


class AgentRuntimeError(GameError):
    """Agent Runtime 领域错误基类。"""

    def __init__(
        self, code: str, message: str, status_code: int = 409
    ) -> None:
        super().__init__(code, message, status_code)


class AgentRuntimeStateError(AgentRuntimeError):
    def __init__(self, message: str) -> None:
        super().__init__("AGENT_RUN_STATE_INVALID", message, 409)


class AgentRuntimeTransitionError(AgentRuntimeError):
    def __init__(
        self,
        message: str,
        *,
        current_node: str = "",
        target_node: str = "",
    ) -> None:
        super().__init__("AGENT_RUN_INVALID_TRANSITION", message, 409)
        self.current_node = current_node
        self.target_node = target_node


class AgentRuntimeConcurrencyError(AgentRuntimeError):
    def __init__(self, run_id: int, *, expected: int, current: int) -> None:
        super().__init__(
            "AGENT_RUN_CONFLICT",
            f"Agent 运行状态已被并发更新（run={run_id}, "
            f"expected={expected}, current={current}），请重试",
            409,
        )
        self.run_id = run_id
        self.expected = expected
        self.current = current


class AgentRuntimeAborted(AgentRuntimeError):
    """运行被取消或超时：调用方应中止当前节点并回滚未完成回合。"""

    def __init__(
        self,
        kind: str,
        message: str,
        *,
        node: str = "",
        run_id: int | None = None,
    ) -> None:
        if kind == "timeout":
            code = "AGENT_RUN_TIMEOUT"
        elif kind == "cancelled":
            code = "AGENT_RUN_CANCELLED"
        else:
            code = "AGENT_RUN_ABORTED"
        super().__init__(code, message, 409)
        self.kind = kind
        self.node = node
        self.run_id = run_id


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def initial_state(
    *,
    room_id: int,
    turn_id: str,
    kind: str = "action",
    input_payload: dict[str, Any] | None = None,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """构造一次运行的初始类型化状态（load_context 正在执行）。"""
    if not int(room_id or 0):
        raise AgentRuntimeStateError("room_id 必须为正整数")
    if not str(turn_id or "").strip():
        raise AgentRuntimeStateError("turn_id 不能为空")
    if not str(kind or "").strip():
        raise AgentRuntimeStateError("kind 不能为空")
    now = _now_iso()
    node_states = {
        node: {
            "status": "pending",
            "attempt": 0,
            "started_at": None,
            "finished_at": None,
            "error": None,
        }
        for node in RUNTIME_NODES
    }
    node_states[LOAD_CONTEXT] = {
        "status": "running",
        "attempt": 1,
        "started_at": now,
        "finished_at": None,
        "error": None,
    }
    return {
        "schema_version": AGENT_RUNTIME_SCHEMA_VERSION,
        "state_version": 1,
        "run_id": None,
        "room_id": int(room_id),
        "turn_id": str(turn_id).strip(),
        "kind": str(kind).strip(),
        "status": "running",
        "current_node": LOAD_CONTEXT,
        "completed_nodes": [],
        "node_states": node_states,
        "artifacts": {},
        "error": None,
        "metrics": {},
        "outcome": "running",
        "terminal_reason": "",
        "retries": [],
        "retry_count": 0,
        "input": copy.deepcopy(dict(input_payload or {})),
        "trace_id": str((input_payload or {}).get("trace_id") or ""),
        "checkpoint_seq": 0,
        "timeout_seconds": max(1, int(timeout_seconds or 120)),
        "created_at": now,
        "updated_at": now,
        "finished_at": None,
    }


def validate_state(state: Any) -> dict[str, Any]:
    """校验类型化状态的 schema/字段/节点集合；返回原状态便于链式使用。"""
    if not isinstance(state, dict):
        raise AgentRuntimeStateError("运行状态必须是 JSON 对象")
    if state.get("schema_version") != AGENT_RUNTIME_SCHEMA_VERSION:
        raise AgentRuntimeStateError(
            f"不支持的运行状态版本：{state.get('schema_version')}"
        )
    version = state.get("state_version")
    if not isinstance(version, int) or version < 1:
        raise AgentRuntimeStateError("state_version 必须为正整数")
    if not isinstance(state.get("room_id"), int) or state["room_id"] <= 0:
        raise AgentRuntimeStateError("room_id 必须为正整数")
    for key in ("turn_id", "kind"):
        if not isinstance(state.get(key), str) or not state[key].strip():
            raise AgentRuntimeStateError(f"{key} 不能为空")
    status = state.get("status")
    if status not in RUNTIME_RUN_STATUSES:
        raise AgentRuntimeStateError(f"非法运行状态：{status}")
    current_node = state.get("current_node")
    if current_node not in RUNTIME_NODE_INDEX:
        raise AgentRuntimeStateError(f"非法节点：{current_node}")
    node_states = state.get("node_states")
    if not isinstance(node_states, dict):
        raise AgentRuntimeStateError("node_states 必须是对象")
    for node in RUNTIME_NODES:
        record = node_states.get(node)
        if not isinstance(record, dict):
            raise AgentRuntimeStateError(f"缺少节点状态：{node}")
        if record.get("status") not in RUNTIME_NODE_STATUSES:
            raise AgentRuntimeStateError(
                f"节点 {node} 状态非法：{record.get('status')}"
            )
        attempt = record.get("attempt")
        if not isinstance(attempt, int) or attempt < 0:
            raise AgentRuntimeStateError(f"节点 {node} attempt 非法")
    completed = state.get("completed_nodes")
    if not isinstance(completed, list):
        raise AgentRuntimeStateError("completed_nodes 必须是列表")
    if any(node not in RUNTIME_NODE_INDEX for node in completed):
        raise AgentRuntimeStateError("completed_nodes 含非法节点")
    if len(set(completed)) != len(completed):
        raise AgentRuntimeStateError("completed_nodes 存在重复节点")
    if not isinstance(state.get("artifacts"), dict):
        raise AgentRuntimeStateError("artifacts 必须是对象")
    if not isinstance(state.get("metrics"), dict):
        raise AgentRuntimeStateError("metrics 必须是对象")
    if not isinstance(state.get("input"), dict):
        raise AgentRuntimeStateError("input 必须是对象")
    if "trace_id" in state and not isinstance(state.get("trace_id"), str):
        raise AgentRuntimeStateError("trace_id 必须是字符串")
    if not isinstance(state.get("retries"), list):
        raise AgentRuntimeStateError("retries 必须是列表")
    for key in ("retry_count", "checkpoint_seq", "timeout_seconds"):
        value = state.get(key)
        if not isinstance(value, int) or value < 0:
            raise AgentRuntimeStateError(f"{key} 必须为非负整数")
    return state


def _clone(state: dict[str, Any]) -> dict[str, Any]:
    validate_state(state)
    return copy.deepcopy(state)


def _touch(state: dict[str, Any], now: str | None = None) -> None:
    timestamp = now or _now_iso()
    state["state_version"] = int(state["state_version"]) + 1
    state["updated_at"] = timestamp


def _next_nodes(node: str) -> tuple[str, ...]:
    return RUNTIME_NODE_GRAPH.get(node, ())


def can_transition(state: dict[str, Any], target_node: str) -> bool:
    try:
        validate_state(state)
    except AgentRuntimeError:
        return False
    if state["status"] != "running":
        return False
    return target_node in _next_nodes(str(state["current_node"]))


def complete_node(
    state: dict[str, Any],
    node: str,
    *,
    artifact: dict[str, Any] | None = None,
    next_node: str | None = None,
    metrics: dict[str, Any] | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """完成当前节点并按显式节点图转移（persist 完成后运行 completed）。"""
    new_state = _clone(state)
    current = new_state["current_node"]
    if new_state["status"] != "running":
        raise AgentRuntimeTransitionError(
            f"运行状态为 {new_state['status']}，不能完成节点 {node}",
            current_node=current,
            target_node=node,
        )
    if node != current:
        raise AgentRuntimeTransitionError(
            f"只能完成当前节点 {current}，收到 {node}",
            current_node=current,
            target_node=node,
        )
    record = new_state["node_states"][node]
    if record["status"] != "running":
        raise AgentRuntimeTransitionError(
            f"节点 {node} 当前状态为 {record['status']}，不能重复完成",
            current_node=current,
            target_node=node,
        )
    allowed = _next_nodes(node)
    if next_node is None:
        # 单后继节点默认沿图前进；多后继必须显式指定；无后继（persist）即终点。
        if len(allowed) == 1:
            next_node = allowed[0]
        elif allowed:
            raise AgentRuntimeTransitionError(
                f"节点 {node} 存在多个后继，必须显式指定：{'/'.join(allowed)}",
                current_node=current,
                target_node=node,
            )
    elif next_node not in allowed:
        raise AgentRuntimeTransitionError(
            f"非法节点转移：{node} -> {next_node}",
            current_node=current,
            target_node=str(next_node),
        )
    timestamp = now or _now_iso()
    record["status"] = "done"
    record["finished_at"] = timestamp
    record["error"] = None
    if node not in new_state["completed_nodes"]:
        new_state["completed_nodes"].append(node)
    artifact_payload = copy.deepcopy(artifact or {})
    new_state["artifacts"][node] = artifact_payload
    if isinstance(metrics, dict) and metrics:
        merged = dict(new_state.get("metrics") or {})
        merged.update(copy.deepcopy(metrics))
        new_state["metrics"] = merged
    if next_node is None:
        new_state["status"] = "completed"
        new_state["outcome"] = "completed"
        new_state["terminal_reason"] = "completed"
        new_state["finished_at"] = timestamp
        new_state["error"] = None
    else:
        next_record = new_state["node_states"][next_node]
        next_record["status"] = "running"
        next_record["attempt"] = int(next_record.get("attempt") or 0) + 1
        next_record["started_at"] = timestamp
        next_record["finished_at"] = None
        next_record["error"] = None
        new_state["current_node"] = next_node
    _touch(new_state, timestamp)
    validate_state(new_state)
    return new_state


def short_circuit_state(
    state: dict[str, Any],
    node: str,
    *,
    reason: str,
    artifact: dict[str, Any] | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """提前收束（如拒绝/元规则拒绝/重复行动）：当前节点完成，其余节点标记 skipped。"""
    new_state = _clone(state)
    current = new_state["current_node"]
    if new_state["status"] != "running" or node != current:
        raise AgentRuntimeTransitionError(
            f"当前节点 {current}/状态 {new_state['status']} 不能短路 {node}",
            current_node=current,
            target_node=node,
        )
    record = new_state["node_states"][node]
    if record["status"] != "running":
        raise AgentRuntimeTransitionError(
            f"节点 {node} 当前状态为 {record['status']}，不能短路",
            current_node=current,
            target_node=node,
        )
    timestamp = now or _now_iso()
    record["status"] = "done"
    record["finished_at"] = timestamp
    if node not in new_state["completed_nodes"]:
        new_state["completed_nodes"].append(node)
    new_state["artifacts"][node] = copy.deepcopy(artifact or {})
    start_index = RUNTIME_NODE_INDEX[node]
    for remaining in RUNTIME_NODES[start_index + 1 :]:
        remaining_record = new_state["node_states"][remaining]
        if remaining_record["status"] == "pending":
            remaining_record["status"] = "skipped"
            remaining_record["finished_at"] = timestamp
    new_state["status"] = "completed"
    new_state["outcome"] = "short_circuit"
    new_state["terminal_reason"] = str(reason or "short_circuit")
    new_state["finished_at"] = timestamp
    new_state["error"] = None
    _touch(new_state, timestamp)
    validate_state(new_state)
    return new_state


def fail_node_state(
    state: dict[str, Any],
    node: str,
    *,
    message: str,
    error_kind: str = "",
    code: str = "AGENT_RUN_FAILED",
    retryable: bool = True,
    details: dict[str, Any] | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """当前节点失败：保留节点与已完成产物，可由 retry_state 从失败节点重试。"""
    new_state = _clone(state)
    current = new_state["current_node"]
    if new_state["status"] != "running" or node != current:
        raise AgentRuntimeTransitionError(
            f"当前节点 {current}/状态 {new_state['status']} 不能失败 {node}",
            current_node=current,
            target_node=node,
        )
    record = new_state["node_states"][node]
    if record["status"] != "running":
        raise AgentRuntimeTransitionError(
            f"节点 {node} 当前状态为 {record['status']}，不能标记失败",
            current_node=current,
            target_node=node,
        )
    timestamp = now or _now_iso()
    error = {
        "code": str(code or "AGENT_RUN_FAILED"),
        "message": str(message or "")[:500],
        "error_kind": str(error_kind or ""),
        "node": node,
        "retryable": bool(retryable),
        "details": copy.deepcopy(dict(details or {})),
    }
    record["status"] = "failed"
    record["finished_at"] = timestamp
    record["error"] = error
    new_state["status"] = "failed"
    new_state["outcome"] = "failed"
    new_state["terminal_reason"] = str(error_kind or code or "failed")
    new_state["error"] = error
    new_state["finished_at"] = timestamp
    _touch(new_state, timestamp)
    validate_state(new_state)
    return new_state


def cancel_state(
    state: dict[str, Any],
    *,
    reason: str = "",
    node: str | None = None,
    now: str | None = None,
) -> dict[str, Any]:
    """取消运行中的状态机。"""
    new_state = _clone(state)
    current = new_state["current_node"]
    if new_state["status"] != "running":
        raise AgentRuntimeTransitionError(
            f"运行状态为 {new_state['status']}，不能取消",
            current_node=current,
            target_node=node or current,
        )
    if node is not None and node != current:
        raise AgentRuntimeTransitionError(
            f"只能取消当前节点 {current}，收到 {node}",
            current_node=current,
            target_node=node,
        )
    timestamp = now or _now_iso()
    record = new_state["node_states"][current]
    if record["status"] in {"running", "pending"}:
        record["status"] = "cancelled"
        record["finished_at"] = timestamp
    error = {
        "code": "AGENT_RUN_CANCELLED",
        "message": str(reason or "运行已取消")[:500],
        "error_kind": "cancelled",
        "node": current,
        "retryable": False,
        "details": {},
    }
    record["error"] = error
    new_state["status"] = "cancelled"
    new_state["outcome"] = "cancelled"
    new_state["terminal_reason"] = "cancelled"
    new_state["error"] = error
    new_state["finished_at"] = timestamp
    _touch(new_state, timestamp)
    validate_state(new_state)
    return new_state


def interrupt_state(
    state: dict[str, Any],
    *,
    reason: str = "",
    error_kind: str = "stale",
    code: str = "AGENT_RUN_STALE",
    now: str | None = None,
) -> dict[str, Any]:
    """中断运行（进程崩溃/租约过期/超时回收），保留从当前节点恢复的入口。"""
    new_state = _clone(state)
    current = new_state["current_node"]
    if new_state["status"] != "running":
        raise AgentRuntimeTransitionError(
            f"运行状态为 {new_state['status']}，不能中断",
            current_node=current,
            target_node=current,
        )
    timestamp = now or _now_iso()
    record = new_state["node_states"][current]
    record["status"] = "interrupted"
    record["finished_at"] = timestamp
    error = {
        "code": str(code or "AGENT_RUN_STALE"),
        "message": str(reason or "运行中断")[:500],
        "error_kind": str(error_kind or "stale"),
        "node": current,
        "retryable": True,
        "details": {},
    }
    record["error"] = error
    new_state["status"] = "interrupted"
    new_state["outcome"] = "interrupted"
    new_state["terminal_reason"] = str(error_kind or "interrupted")
    new_state["error"] = error
    new_state["finished_at"] = timestamp
    _touch(new_state, timestamp)
    validate_state(new_state)
    return new_state


def _reset_from_node(
    state: dict[str, Any],
    *,
    from_node: str,
    reason: str,
    now: str | None = None,
) -> dict[str, Any]:
    if from_node not in RUNTIME_NODE_INDEX:
        raise AgentRuntimeTransitionError(
            f"非法恢复节点：{from_node}",
            current_node=str(state.get("current_node") or ""),
            target_node=from_node,
        )
    start_index = RUNTIME_NODE_INDEX[from_node]
    timestamp = now or _now_iso()
    new_state = _clone(state)
    for node in RUNTIME_NODES[start_index:]:
        record = new_state["node_states"][node]
        previous_attempt = int(record.get("attempt") or 0)
        if node == from_node:
            record["status"] = "running"
            record["attempt"] = max(1, previous_attempt) + (
                1 if previous_attempt > 0 else 0
            )
            record["started_at"] = timestamp
            record["finished_at"] = None
            record["error"] = None
        else:
            record["status"] = "pending"
            record["attempt"] = previous_attempt
            record["started_at"] = None
            record["finished_at"] = None
            record["error"] = None
        if node in new_state["completed_nodes"]:
            new_state["completed_nodes"].remove(node)
        new_state["artifacts"].pop(node, None)
    new_state["current_node"] = from_node
    new_state["status"] = "running"
    new_state["outcome"] = "running"
    new_state["terminal_reason"] = ""
    new_state["error"] = None
    new_state["finished_at"] = None
    new_state["retry_count"] = int(new_state.get("retry_count") or 0) + 1
    new_state["retries"].append(
        {
            "node": from_node,
            "reason": str(reason or "")[:200],
            "at": timestamp,
            "state_version": int(new_state["state_version"]) + 1,
        }
    )
    _touch(new_state, timestamp)
    validate_state(new_state)
    return new_state


def retry_state(
    state: dict[str, Any],
    *,
    from_node: str | None = None,
    reason: str = "retry",
    now: str | None = None,
) -> dict[str, Any]:
    """从失败/中断状态重试：默认重试当前失败节点，也可从更早节点重放。"""
    new_state = _clone(state)
    if new_state["status"] not in {"failed", "interrupted"}:
        raise AgentRuntimeTransitionError(
            f"运行状态为 {new_state['status']}，不能重试",
            current_node=new_state["current_node"],
            target_node=from_node or new_state["current_node"],
        )
    target = from_node or str(new_state["current_node"])
    return _reset_from_node(new_state, from_node=target, reason=reason, now=now)


def resume_state(
    state: dict[str, Any],
    *,
    from_node: str | None = None,
    reason: str = "resume",
    now: str | None = None,
) -> dict[str, Any]:
    """从中断状态恢复；默认从当前被中断的节点继续。"""
    new_state = _clone(state)
    if new_state["status"] != "interrupted":
        raise AgentRuntimeTransitionError(
            f"运行状态为 {new_state['status']}，不能恢复",
            current_node=new_state["current_node"],
            target_node=from_node or new_state["current_node"],
        )
    target = from_node or str(new_state["current_node"])
    return _reset_from_node(new_state, from_node=target, reason=reason, now=now)


def state_summary(state: dict[str, Any]) -> dict[str, Any]:
    """运行摘要（用于质量中台/调试快照，不暴露完整 artifact）。"""
    validate_state(state)
    return {
        "schema_version": state["schema_version"],
        "state_version": int(state["state_version"]),
        "run_id": state.get("run_id"),
        "room_id": int(state["room_id"]),
        "turn_id": state["turn_id"],
        "trace_id": str(state.get("trace_id") or ""),
        "kind": state["kind"],
        "status": state["status"],
        "outcome": state.get("outcome") or "",
        "current_node": state["current_node"],
        "completed_nodes": list(state.get("completed_nodes") or []),
        "retry_count": int(state.get("retry_count") or 0),
        "checkpoint_seq": int(state.get("checkpoint_seq") or 0),
        "error": copy.deepcopy(state.get("error")),
        "node_states": copy.deepcopy(state.get("node_states") or {}),
        "metrics": copy.deepcopy(state.get("metrics") or {}),
    }
