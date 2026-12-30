"""多 Agent 协作运行时契约（P2-1）。

提供：
- A2A 消息 schema v2（版本化字段、校验、序列化）；
- Agent 角色策略（单写者 host、只读观察者 ai_player / kp_assist / character / item 等）
  与任务优先级数据表；
- 统一上下文投影协议：按角色与 visibility 允许列表裁剪，隐藏 GM/角色私有信息；
- 循环与死锁保护：同一 trace 调用链环检测、最大跳数/深度、重复 request_id、
  deadline 超时拦截。
"""

from __future__ import annotations

import copy
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

from app.domain.errors import GameError
from app.domain.play_mode import (
    STORY_PRIVATE_CHARACTER_FIELDS,
    character_visibility_policy,
)
from app.domain.prompt_context import compact_user_context, prepare_llm_user_context

A2A_MESSAGE_SCHEMA_VERSION = "a2a.message.v2"
COLLABORATION_PROTOCOL_VERSION = "agent_collaboration.v1"
CONTEXT_PROJECTION_PROTOCOL_VERSION = "agent_context_projection.v1"

VALID_VISIBILITIES = (
    "table",
    "gm",
    "player_self",
    "character",
    "system",
    "private",
)
_SENSITIVE_OBSERVER_KEYS = frozenset(
    {
        "gm_truth",
        "secret",
        "secret_line",
        "hidden_identity",
        "knowledge_tiers",
        "hook_events",
        "hook_meta",
        "hook_pending",
        "hook_status",
        "hook_resolutions",
        "secret_threads",
        "keeper",
        "internal_notes",
        "story_bible",
        "character_ledger",
        "world_ledger",
    }
)
_AI_PLAYER_ALLOWED_KEYS = frozenset(
    {
        "title",
        "difficulty",
        "world",
        "state",
        "messages",
        "character",
        "party",
        "scene",
        "module",
        "ruleset",
        "action",
        "action_text",
        "text",
        "question",
        "options",
        "index",
        "items",
        "context",
        "history",
        "recent",
        "public_snapshot",
        "premise",
        "mode",
        "phase",
    }
)
_CHARACTER_AGENT_ALLOWED_KEYS = frozenset(
    {
        "character",
        "draft",
        "messages",
        "requirements",
        "slot",
        "ruleset_id",
        "content_pack_id",
        "intent",
        "form",
        "default_sheet",
        "story_brief",
        "public_snapshot",
    }
)


class A2ACollaborationError(GameError):
    """多 Agent 协作契约/权限/循环错误。"""

    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(code, message, status_code)


@dataclass(frozen=True)
class AgentRolePolicy:
    agent_id: str
    display_name: str
    state_writer: bool
    read_only: bool
    can_call_tools: bool
    allowed_visibilities: tuple[str, ...]
    default_priority: int
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "allowed_visibilities": list(self.allowed_visibilities),
        }


ROLE_POLICIES: dict[str, AgentRolePolicy] = {
    "host_agent": AgentRolePolicy(
        agent_id="host_agent",
        display_name="对局主持 Agent",
        state_writer=True,
        read_only=False,
        can_call_tools=True,
        allowed_visibilities=("gm", "table", "player_self", "system"),
        default_priority=10,
        description="唯一拥有对局状态写权限的 Agent；所有工具网关写入由它发起。",
    ),
    "kp_assist": AgentRolePolicy(
        agent_id="kp_assist",
        display_name="真人 KP 辅助 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("gm", "table"),
        default_priority=20,
        description="只读顾问：可读 GM 视图，只输出建议，不直接改房间状态。",
    ),
    "ai_director": AgentRolePolicy(
        agent_id="ai_director",
        display_name="AI 同伴调度 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("table",),
        default_priority=25,
        description="只读调度：选择发言 AI 座位，不写房间剧情状态。",
    ),
    "ai_player_agent": AgentRolePolicy(
        agent_id="ai_player_agent",
        display_name="AI 玩家 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("table",),
        default_priority=30,
        description="只读提出行动提议；由人类/主持流程采纳后才由状态写者落库。",
    ),
    "character_agent": AgentRolePolicy(
        agent_id="character_agent",
        display_name="角色创建 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("character",),
        default_priority=30,
        description="只读读取角色创建表单/draft，输出增量建议；写回由 CharacterService 负责。",
    ),
    "item_agent": AgentRolePolicy(
        agent_id="item_agent",
        display_name="道具 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("gm", "table"),
        default_priority=40,
        description="只读根据场景生成道具模板；实际发放入库由工具网关执行。",
    ),
    "action_option_agent": AgentRolePolicy(
        agent_id="action_option_agent",
        display_name="行动选项 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("table",),
        default_priority=45,
        description="只读生成行动选项建议，不修改状态。",
    ),
    "secret_agent": AgentRolePolicy(
        agent_id="secret_agent",
        display_name="暗线私聊 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("player_self", "gm"),
        default_priority=55,
        description="只读处理单个玩家暗线对话，不直接改主线公开状态。",
    ),
    "branch_agent": AgentRolePolicy(
        agent_id="branch_agent",
        display_name="动态分支/故事链路 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("gm", "table"),
        default_priority=60,
        description="只读生成候选分支/链路结构，由平台校验与服务端写回。",
    ),
    "story_agent": AgentRolePolicy(
        agent_id="story_agent",
        display_name="故事生成/筹备 Agent",
        state_writer=False,
        read_only=True,
        can_call_tools=False,
        allowed_visibilities=("gm", "table", "character"),
        default_priority=70,
        description="开局前故事生成/筹备，不直接改对局运行状态。",
    ),
}
_ROLE_ALIASES = {
    "gm": "host_agent",
    "host": "host_agent",
    "gm.custom": "host_agent",
    "gm.coc": "host_agent",
    "gm.dnd": "host_agent",
    "gm.assist": "kp_assist",
    "ai_player": "ai_player_agent",
    "ai.player": "ai_player_agent",
    "character": "character_agent",
    "item.agent": "item_agent",
    "action.options": "action_option_agent",
    "secret.thread": "secret_agent",
    "branch.agent": "branch_agent",
    "story.generator": "story_agent",
    "story.prep": "story_agent",
    "system": "host_agent",
}

# 任务优先级（数值小优先）；与 AgentJob 调度优先级同向，只读观察者不会抢先写状态。
TASK_PRIORITIES: dict[str, int] = {
    "host.turn": 10,
    "host.start": 10,
    "host.plan": 10,
    "host.narrate": 10,
    "kp.assist": 20,
    "ai.director": 25,
    "ai.player.action": 30,
    "ai.player.chat": 30,
    "character.chat": 30,
    "item.create": 40,
    "action.options": 45,
    "secret.open": 50,
    "secret.reply": 55,
    "branch.plan": 60,
    "story.prefetch": 70,
    "story.draft": 70,
}


def normalize_agent_id(agent_id: str) -> str:
    key = str(agent_id or "").strip()
    if key in ROLE_POLICIES:
        return key
    return _ROLE_ALIASES.get(key, key)


def role_policy(agent_id: str) -> AgentRolePolicy:
    normalized = normalize_agent_id(agent_id)
    policy = ROLE_POLICIES.get(normalized)
    if policy is None:
        # 未登记角色按最小权限只读观察者处理，未知 Agent 不能写状态或读 GM 视图。
        return AgentRolePolicy(
            agent_id=normalized or "unknown",
            display_name=normalized or "unknown",
            state_writer=False,
            read_only=True,
            can_call_tools=False,
            allowed_visibilities=("table",),
            default_priority=100,
            description="未登记角色默认只读、仅 table 可见性。",
        )
    return policy


def agent_task_priority(agent_id: str, task: str = "") -> int:
    task_key = str(task or "").strip()
    if task_key in TASK_PRIORITIES:
        return int(TASK_PRIORITIES[task_key])
    return int(role_policy(agent_id).default_priority)


@dataclass
class AgentMessage:
    message_id: str
    trace_id: str
    request_id: str
    from_agent: str
    to_agent: str
    task: str
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = A2A_MESSAGE_SCHEMA_VERSION
    visibility: str = "table"
    priority: int = 0
    hop_count: int = 0
    max_hops: int = 6
    deadline_ms: int = 0
    mutates_state: bool = False
    read_only: bool = True
    parent_message_id: str = ""
    created_at: str = ""

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if not self.priority:
            self.priority = agent_task_priority(self.to_agent, self.task)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AgentMessage":
        if not isinstance(raw, dict):
            raise A2ACollaborationError("A2A_MESSAGE_INVALID", "A2A 消息必须是对象", 422)
        payload = raw.get("payload")
        if payload is None:
            payload = {}
        if not isinstance(payload, dict):
            raise A2ACollaborationError(
                "A2A_MESSAGE_INVALID", "A2A payload 必须是对象", 422
            )
        try:
            priority = int(raw.get("priority") or 0)
            hop_count = int(raw.get("hop_count") or 0)
            max_hops = int(raw.get("max_hops") or 6)
            deadline_ms = int(raw.get("deadline_ms") or 0)
        except (TypeError, ValueError) as exc:
            raise A2ACollaborationError(
                "A2A_MESSAGE_INVALID", "A2A 数值字段非法", 422
            ) from exc
        message = cls(
            message_id=str(raw.get("message_id") or ""),
            trace_id=str(raw.get("trace_id") or ""),
            request_id=str(raw.get("request_id") or ""),
            from_agent=str(raw.get("from_agent") or ""),
            to_agent=str(raw.get("to_agent") or ""),
            task=str(raw.get("task") or ""),
            payload=copy.deepcopy(payload),
            schema_version=str(
                raw.get("schema_version") or A2A_MESSAGE_SCHEMA_VERSION
            ),
            visibility=str(raw.get("visibility") or "table"),
            priority=priority,
            hop_count=hop_count,
            max_hops=max_hops,
            deadline_ms=deadline_ms,
            mutates_state=bool(raw.get("mutates_state")),
            read_only=bool(raw.get("read_only", True)),
            parent_message_id=str(raw.get("parent_message_id") or ""),
            created_at=str(raw.get("created_at") or ""),
        )
        message.validate()
        return message

    def validate(self) -> None:
        if self.schema_version != A2A_MESSAGE_SCHEMA_VERSION:
            raise A2ACollaborationError(
                "A2A_SCHEMA_UNSUPPORTED",
                f"不支持的 A2A schema：{self.schema_version}",
                422,
            )
        for field_name in ("message_id", "trace_id", "request_id", "from_agent", "to_agent", "task"):
            if not str(getattr(self, field_name) or "").strip():
                raise A2ACollaborationError(
                    "A2A_MESSAGE_INVALID", f"A2A 消息缺少字段：{field_name}", 422
                )
        if self.visibility not in VALID_VISIBILITIES:
            raise A2ACollaborationError(
                "A2A_VISIBILITY_INVALID",
                f"非法 A2A 可见性：{self.visibility}",
                422,
            )
        if self.hop_count < 0 or self.max_hops < 1 or self.hop_count > self.max_hops:
            raise A2ACollaborationError(
                "A2A_LOOP_DETECTED",
                f"A2A 跳数越界：{self.hop_count}/{self.max_hops}",
                409,
            )
        if self.deadline_ms < 0:
            raise A2ACollaborationError(
                "A2A_MESSAGE_INVALID", "deadline_ms 不能为负", 422
            )


def new_message(
    *,
    from_agent: str,
    to_agent: str,
    task: str,
    payload: dict[str, Any] | None = None,
    trace_id: str = "",
    request_id: str = "",
    visibility: str = "table",
    hop_count: int = 0,
    max_hops: int = 6,
    deadline_ms: int = 0,
    mutates_state: bool = False,
    parent_message_id: str = "",
) -> AgentMessage:
    role = role_policy(to_agent)
    return AgentMessage(
        message_id=f"msg-{secrets.token_hex(8)}",
        trace_id=str(trace_id or f"trace-{secrets.token_hex(8)}"),
        request_id=str(request_id or f"req-{secrets.token_hex(6)}"),
        from_agent=str(from_agent),
        to_agent=str(to_agent),
        task=str(task),
        payload=copy.deepcopy(dict(payload or {})),
        visibility=str(visibility),
        priority=agent_task_priority(to_agent, task),
        hop_count=int(hop_count),
        max_hops=int(max_hops),
        deadline_ms=int(deadline_ms),
        mutates_state=bool(mutates_state),
        read_only=not role.state_writer,
        parent_message_id=str(parent_message_id or ""),
    )


def _scrub_terms(value: Any, terms: tuple[str, ...]) -> Any:
    if not terms:
        return value
    if isinstance(value, str):
        text = value
        for term in terms:
            if len(term) >= 4 and term in text:
                text = text.replace(term, "……")
        return text
    if isinstance(value, list):
        return [_scrub_terms(item, terms) for item in value]
    if isinstance(value, dict):
        return {key: _scrub_terms(item, terms) for key, item in value.items()}
    return value


def _strip_sensitive(value: Any, *, allowed_keys: frozenset[str] | None = None) -> Any:
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            if key in _SENSITIVE_OBSERVER_KEYS:
                continue
            if key in STORY_PRIVATE_CHARACTER_FIELDS:
                continue
            cleaned[key] = _strip_sensitive(item, allowed_keys=allowed_keys)
        return cleaned
    if isinstance(value, list):
        return [_strip_sensitive(item, allowed_keys=allowed_keys) for item in value]
    return value


def project_context_for_agent(
    agent_id: str,
    context: dict[str, Any] | None,
    *,
    visibility: str = "table",
    viewer_profile_id: int | None = None,
    play_mode: str = "roleplay",
    story_injection: str = "story_agent",
    hidden_terms: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """统一上下文投影协议：按角色边界与 visibility 过滤上下文。

    - host_agent / kp_assist 可读 gm/table 视图（仍遵循 play_mode 角色隐藏策略）；
    - ai_player_agent 仅 table 公共视图：剥离 gm_truth/NPC 秘密/隐藏身份/钩子/暗线等；
    - character_agent 仅角色创建视图白名单字段；
    - 请求超出角色 allowed_visibilities 的 visibility 直接拒绝（越权隔离）。
    """
    role_agent = normalize_agent_id(agent_id)
    policy = role_policy(role_agent)
    requested_visibility = str(visibility or "table")
    if requested_visibility not in VALID_VISIBILITIES:
        raise A2ACollaborationError(
            "A2A_VISIBILITY_INVALID",
            f"非法上下文可见性：{requested_visibility}",
            422,
        )
    if requested_visibility not in policy.allowed_visibilities:
        raise A2ACollaborationError(
            "A2A_VISIBILITY_DENIED",
            f"Agent {role_agent} 无权读取 {requested_visibility} 可见性上下文",
            403,
        )
    source = context if isinstance(context, dict) else {}
    if role_agent in {"host_agent", "kp_assist", "item_agent", "branch_agent", "story_agent"}:
        compacted = compact_user_context(source)
        projected = prepare_llm_user_context(
            compacted,
            play_mode=play_mode,
            story_injection=story_injection,
            hidden_terms=hidden_terms or (),
            viewer_profile_id=viewer_profile_id,
        )
        terms = tuple(str(item) for item in (hidden_terms or ()) if str(item).strip())
        return _scrub_terms(projected, terms)
    if role_agent == "character_agent":
        projected = {
            key: copy.deepcopy(value)
            for key, value in source.items()
            if key in _CHARACTER_AGENT_ALLOWED_KEYS
        }
        return _strip_sensitive(projected)
    if role_agent == "ai_player_agent":
        compacted = compact_user_context(source)
        projected = {
            key: copy.deepcopy(value)
            for key, value in compacted.items()
            if key in _AI_PLAYER_ALLOWED_KEYS
        }
        # AI 玩家只能看到公开桌面信息与自己的公开角色数据，任何私密字段都剥除。
        cleaned = _strip_sensitive(projected)
        if isinstance(cleaned.get("state"), dict):
            state = cleaned["state"]
            for key in (
                "hook_meta",
                "hook_pending",
                "hook_status",
                "npc_trust",
                "secret_threads",
                "story_chains",
                "dynamic_branch",
                "prep_characters",
                "pending_gm_approval",
            ):
                state.pop(key, None)
        if isinstance(cleaned.get("world"), dict):
            world = cleaned["world"]
            for key in ("hook_events", "dynamic_branch", "story_chain", "quality_experiment"):
                world.pop(key, None)
        return cleaned
    if role_agent == "secret_agent":
        projected = {
            key: copy.deepcopy(value)
            for key, value in source.items()
            if key not in {"party", "world_ledger", "character_ledger"}
        }
        return _strip_sensitive(projected)
    # 其他只读观察者：仅保留非敏感公共键。
    compacted = compact_user_context(source)
    return _strip_sensitive(compacted)


def projection_metadata(
    agent_id: str, *, visibility: str = "table"
) -> dict[str, Any]:
    policy = role_policy(agent_id)
    return {
        "protocol_version": CONTEXT_PROJECTION_PROTOCOL_VERSION,
        "agent_id": policy.agent_id,
        "visibility": str(visibility),
        "state_writer": bool(policy.state_writer),
        "read_only": bool(policy.read_only),
        "can_call_tools": bool(policy.can_call_tools),
        "allowed_visibilities": list(policy.allowed_visibilities),
    }


@dataclass
class _ActiveCall:
    key: str
    from_agent: str
    to_agent: str
    task: str
    request_id: str
    started_at: float
    deadline_at: float | None
    depth: int


class A2ALoopGuard:
    """同一 trace 调用链的循环/死锁/超时保护（进程内并发安全）。"""

    def __init__(
        self,
        *,
        max_hops: int = 6,
        max_depth: int = 4,
        default_timeout_seconds: float = 30.0,
    ) -> None:
        import threading

        self.max_hops = max(1, int(max_hops))
        self.max_depth = max(1, int(max_depth))
        self.default_timeout_seconds = max(0.01, float(default_timeout_seconds))
        self._active: dict[str, list[_ActiveCall]] = {}
        self._lock = threading.Lock()

    def _check_timeout(self, calls: list[_ActiveCall], now: float) -> None:
        for call in calls:
            if call.deadline_at is not None and now > call.deadline_at:
                raise A2ACollaborationError(
                    "A2A_TIMEOUT",
                    f"Agent 调用超时：{call.from_agent}->{call.to_agent}:{call.task}",
                    408,
                )

    def enter(self, message: AgentMessage) -> _ActiveCall:
        import time

        message.validate()
        if message.max_hops > self.max_hops:
            effective_max_hops = self.max_hops
        else:
            effective_max_hops = message.max_hops
        if message.hop_count >= effective_max_hops:
            raise A2ACollaborationError(
                "A2A_LOOP_DETECTED",
                f"A2A 调用达到最大跳数 {effective_max_hops}："
                f"{message.from_agent}->{message.to_agent}:{message.task}",
                409,
            )
        trace_key = str(message.trace_id or message.request_id)
        now = time.monotonic()
        with self._lock:
            active = self._active.setdefault(trace_key, [])
            self._check_timeout(active, now)
            # 重复 request_id 正在执行 = 相互等待/重入死锁。
            if any(call.request_id == message.request_id for call in active):
                raise A2ACollaborationError(
                    "A2A_DEADLOCK_DETECTED",
                    f"检测到重复在途请求 {message.request_id}，疑似死锁",
                    409,
                )
            if len(active) >= self.max_depth:
                raise A2ACollaborationError(
                    "A2A_LOOP_DETECTED",
                    f"A2A 调用链深度超过上限 {self.max_depth}",
                    409,
                )
            # 环检测：新边 (from -> to) 若沿现有活跃边可回到 from，则形成环。
            edges = [(call.from_agent, call.to_agent) for call in active]
            edges.append((message.from_agent, message.to_agent))
            if self._has_cycle_from(edges, message.from_agent, message.to_agent):
                raise A2ACollaborationError(
                    "A2A_LOOP_DETECTED",
                    f"检测到 A2A 调用环：{message.from_agent}->{message.to_agent}"
                    f"（task={message.task}）",
                    409,
                )
            deadline_at = (
                now + max(0.001, float(message.deadline_ms) / 1000.0)
                if int(message.deadline_ms or 0) > 0
                else now + self.default_timeout_seconds
            )
            call = _ActiveCall(
                key=trace_key,
                from_agent=message.from_agent,
                to_agent=message.to_agent,
                task=message.task,
                request_id=message.request_id,
                started_at=now,
                deadline_at=deadline_at,
                depth=len(active) + 1,
            )
            active.append(call)
            return call

    @staticmethod
    def _has_cycle_from(edges: list[tuple[str, str]], source: str, target: str) -> bool:
        # 新增边 source->target：若 target 已能沿现有边到达 source，即闭环。
        if source == target:
            return True
        stack = [target]
        seen: set[str] = set()
        adjacency: dict[str, list[str]] = {}
        for left, right in edges[:-1]:
            adjacency.setdefault(left, []).append(right)
        while stack:
            node = stack.pop()
            if node == source:
                return True
            if node in seen:
                continue
            seen.add(node)
            stack.extend(adjacency.get(node, []))
        return False

    def exit(self, call: _ActiveCall) -> None:
        with self._lock:
            active = self._active.get(call.key)
            if not active:
                return
            self._active[call.key] = [
                item for item in active if item is not call
            ]
            if not self._active[call.key]:
                self._active.pop(call.key, None)

    def active_count(self, trace_id: str = "") -> int:
        with self._lock:
            if trace_id:
                return len(self._active.get(str(trace_id), []))
            return sum(len(items) for items in self._active.values())

    def run(self, message: AgentMessage, executor: Callable[[], Any]) -> tuple[Any, int]:
        """在循环保护下执行一次 A2A 调用，返回 (结果, 当前调用深度)。"""
        call = self.enter(message)
        try:
            result = executor()
            return result, call.depth
        finally:
            self.exit(call)


def collaboration_policy_payload() -> dict[str, Any]:
    return {
        "protocol_version": COLLABORATION_PROTOCOL_VERSION,
        "message_schema_version": A2A_MESSAGE_SCHEMA_VERSION,
        "context_projection_protocol_version": CONTEXT_PROJECTION_PROTOCOL_VERSION,
        "message_schema": {
            "required": [
                "schema_version",
                "message_id",
                "trace_id",
                "request_id",
                "from_agent",
                "to_agent",
                "task",
                "visibility",
            ],
            "visibilities": list(VALID_VISIBILITIES),
            "max_hops_default": 6,
            "read_only_derived_from_role": True,
        },
        "roles": [
            policy.to_dict()
            for policy in sorted(
                ROLE_POLICIES.values(), key=lambda item: (item.default_priority, item.agent_id)
            )
        ],
        "task_priorities": dict(sorted(TASK_PRIORITIES.items(), key=lambda item: (item[1], item[0]))),
        "single_writer_roles": [
            policy.agent_id
            for policy in ROLE_POLICIES.values()
            if policy.state_writer
        ],
        "loop_guard": {
            "max_depth": 4,
            "default_timeout_seconds": 30.0,
            "loop_error": "A2A_LOOP_DETECTED",
            "deadlock_error": "A2A_DEADLOCK_DETECTED",
            "timeout_error": "A2A_TIMEOUT",
        },
    }


__all__ = [
    "A2A_MESSAGE_SCHEMA_VERSION",
    "COLLABORATION_PROTOCOL_VERSION",
    "CONTEXT_PROJECTION_PROTOCOL_VERSION",
    "VALID_VISIBILITIES",
    "AgentRolePolicy",
    "ROLE_POLICIES",
    "TASK_PRIORITIES",
    "AgentMessage",
    "A2ACollaborationError",
    "A2ALoopGuard",
    "agent_task_priority",
    "collaboration_policy_payload",
    "new_message",
    "normalize_agent_id",
    "project_context_for_agent",
    "projection_metadata",
    "role_policy",
]
