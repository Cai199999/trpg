"""工具权限元数据与统一 Policy Guard（P1-2）。

所有工具的权限语义集中在本模块的数据表中，而不是散落在各 handler 内部：
- `access`: read / write；
- `idempotent`: 同一上下文重复调用是否可复用结果；
- `risk_level`: low / medium / high / critical；
- `visibility`: public / gm_only / internal；
- `allowed_agents`: 允许调用的 Agent 身份；
- `allowed_phases`: 允许调用的 Runtime 节点阶段；
- `requires_confirmation`: 是否要求调用方已获得确认（内部可信调用或显式 confirmed）。

ToolRegistry.execute 在执行任何 handler 之前统一经过 `ToolPolicyGuard.evaluate`，
未注册元数据的工具默认拒绝（白名单原则）；handler 内的业务校验继续保留。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Sequence

from app.domain.rulesets.tools import ToolSpec

HOST_AGENT = "host_agent"
HUMAN_GM = "human_gm"
KP_ASSIST = "kp_assist"
AI_PLAYER = "ai_player"
SYSTEM = "system"

ACCESS_READ = "read"
ACCESS_WRITE = "write"
RISK_LOW = "low"
RISK_MEDIUM = "medium"
RISK_HIGH = "high"
RISK_CRITICAL = "critical"
VISIBILITY_PUBLIC = "public"
VISIBILITY_GM_ONLY = "gm_only"
VISIBILITY_INTERNAL = "internal"

PUBLIC_AGENTS: tuple[str, ...] = (
    HOST_AGENT,
    HUMAN_GM,
    KP_ASSIST,
    AI_PLAYER,
    SYSTEM,
)
GM_AGENTS: tuple[str, ...] = (HOST_AGENT, HUMAN_GM, KP_ASSIST, SYSTEM)
HOST_ONLY_AGENTS: tuple[str, ...] = (HOST_AGENT, SYSTEM)

# 行动 Runtime 的 tool_loop/validate/auto 及直接引擎/真人 KP 辅助调用阶段。
COMMON_PHASES: tuple[str, ...] = (
    "tool_loop",
    "validate",
    "auto",
    "start",
    "direct",
    "gm_assist",
)


@dataclass(frozen=True)
class ToolMetadata:
    name: str
    access: str
    idempotent: bool
    risk_level: str
    visibility: str
    allowed_agents: tuple[str, ...]
    allowed_phases: tuple[str, ...]
    requires_confirmation: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool": self.name,
            "access": self.access,
            "idempotent": self.idempotent,
            "risk_level": self.risk_level,
            "visibility": self.visibility,
            "allowed_agents": list(self.allowed_agents),
            "allowed_phases": list(self.allowed_phases),
            "requires_confirmation": self.requires_confirmation,
        }


def _meta(
    name: str,
    *,
    access: str,
    idempotent: bool,
    risk_level: str,
    visibility: str = VISIBILITY_PUBLIC,
    allowed_agents: tuple[str, ...] = PUBLIC_AGENTS,
    allowed_phases: tuple[str, ...] = COMMON_PHASES,
    requires_confirmation: bool = False,
) -> ToolMetadata:
    return ToolMetadata(
        name=name,
        access=access,
        idempotent=bool(idempotent),
        risk_level=risk_level,
        visibility=visibility,
        allowed_agents=tuple(allowed_agents),
        allowed_phases=tuple(allowed_phases),
        requires_confirmation=bool(requires_confirmation),
    )


# 规则工具名 → 权限元数据（数据表；新增规则工具必须在此登记，否则 Policy Guard 拒绝）。
TOOL_METADATA: dict[str, ToolMetadata] = {
    metadata.name: metadata
    for metadata in (
        _meta(
            "roll_dice",
            access=ACCESS_READ,
            idempotent=True,
            risk_level=RISK_LOW,
        ),
        _meta(
            "check_skill",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "move_token",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_LOW,
        ),
        _meta(
            "update_character",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
        ),
        _meta(
            "form_conclusion",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
        ),
        _meta(
            "use_item",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "share_item",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "resolve_node",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "validate", "auto", "direct"),
            requires_confirmation=True,
        ),
        _meta(
            "propose_story_chain",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_CRITICAL,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
            requires_confirmation=True,
        ),
        _meta(
            "ask_player",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_LOW,
            allowed_phases=("tool_loop", "start", "direct", "gm_assist"),
        ),
        _meta(
            "send_gm_message",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "start", "direct"),
        ),
        _meta(
            "open_secret_thread",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "start", "direct"),
        ),
        _meta(
            "send_gm_note",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_LOW,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "gm_assist", "start"),
        ),
        # ---- CoC7e ----
        _meta(
            "coc_check",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "coc_hidden_check",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
        ),
        _meta(
            "coc_spend_luck",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_push_check",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_sanity_check",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "coc_opposed",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "coc_combat_start",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_attack",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_combat_end_turn",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_combat_end",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_damage",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_first_aid",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_death_save",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "validate", "direct"),
        ),
        _meta(
            "coc_mythos_gain",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "coc_psychoanalysis",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "propose_effect",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "npc_repair",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "hook_action",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "discover_clue",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "validate", "auto", "direct"),
        ),
        _meta(
            "item_agent_create",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_INTERNAL,
            allowed_agents=HOST_ONLY_AGENTS,
            allowed_phases=("tool_loop", "direct"),
            requires_confirmation=True,
        ),
        _meta(
            "grant_item",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
            requires_confirmation=True,
        ),
        _meta(
            "trait_grant",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "trait_remove",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "trait_expire",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "validate", "direct"),
        ),
        _meta(
            "coc_lifecycle",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
            requires_confirmation=True,
        ),
        _meta(
            "coc_condition",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "record_world_change",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_INTERNAL,
            allowed_agents=HOST_ONLY_AGENTS,
            allowed_phases=("tool_loop", "validate", "direct"),
            requires_confirmation=True,
        ),
        _meta(
            "npc_talk",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
        ),
        # ---- DnD5e ----
        _meta(
            "dnd_check",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "dnd_save",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "dnd_attack",
            access=ACCESS_WRITE,
            idempotent=True,
            risk_level=RISK_MEDIUM,
        ),
        _meta(
            "dnd_damage",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "dnd_cast_spell",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_HIGH,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "dnd_condition",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            visibility=VISIBILITY_GM_ONLY,
            allowed_agents=GM_AGENTS,
            allowed_phases=("tool_loop", "direct"),
        ),
        _meta(
            "dnd_rest",
            access=ACCESS_WRITE,
            idempotent=False,
            risk_level=RISK_MEDIUM,
            allowed_phases=("tool_loop", "direct"),
        ),
    )
}


def metadata_for(tool_name: str) -> ToolMetadata | None:
    return TOOL_METADATA.get(str(tool_name or ""))


@dataclass(frozen=True)
class ToolPolicyDecision:
    allowed: bool
    code: str = ""
    message: str = ""
    metadata: ToolMetadata | None = None
    agent_id: str = ""
    phase: str = ""
    confirmed: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "allowed": self.allowed,
            "code": self.code,
            "message": self.message,
            "agent": self.agent_id,
            "phase": self.phase,
            "confirmed": self.confirmed,
        }
        if self.metadata is not None:
            payload.update(self.metadata.to_dict())
        return payload


class ToolPolicyGuard:
    """统一工具调用权限守卫：元数据校验 → 可见性/Agent → 阶段 → 确认。"""

    def metadata_for(self, tool_name: str) -> ToolMetadata | None:
        return metadata_for(tool_name)

    def evaluate(
        self,
        ctx: Any,
        spec: ToolSpec,
        args: dict[str, Any] | None = None,
    ) -> ToolPolicyDecision:
        metadata = self.metadata_for(spec.name)
        agent_id = str(getattr(ctx, "agent_id", HOST_AGENT) or HOST_AGENT)
        phase = str(getattr(ctx, "phase", "tool_loop") or "tool_loop")
        payload = args if isinstance(args, dict) else {}
        confirmed = bool(
            getattr(ctx, "confirmation_confirmed", False)
            or payload.get("confirmed") is True
        )
        if metadata is None:
            return ToolPolicyDecision(
                allowed=False,
                code="TOOL_POLICY_METADATA_MISSING",
                message=f"工具未登记权限元数据，默认拒绝：{spec.name}",
                metadata=None,
                agent_id=agent_id,
                phase=phase,
                confirmed=confirmed,
            )
        if agent_id not in metadata.allowed_agents:
            if metadata.visibility != VISIBILITY_PUBLIC:
                return ToolPolicyDecision(
                    allowed=False,
                    code="TOOL_NOT_VISIBLE",
                    message=f"工具对当前 Agent 不可见：{spec.name}",
                    metadata=metadata,
                    agent_id=agent_id,
                    phase=phase,
                    confirmed=confirmed,
                )
            return ToolPolicyDecision(
                allowed=False,
                code="TOOL_AGENT_NOT_ALLOWED",
                message=f"当前 Agent 不允许调用工具：{spec.name}",
                metadata=metadata,
                agent_id=agent_id,
                phase=phase,
                confirmed=confirmed,
            )
        if phase not in metadata.allowed_phases:
            return ToolPolicyDecision(
                allowed=False,
                code="TOOL_PHASE_NOT_ALLOWED",
                message=f"当前阶段（{phase}）不允许调用工具：{spec.name}",
                metadata=metadata,
                agent_id=agent_id,
                phase=phase,
                confirmed=confirmed,
            )
        if metadata.requires_confirmation and not confirmed:
            return ToolPolicyDecision(
                allowed=False,
                code="TOOL_CONFIRMATION_REQUIRED",
                message=f"工具需要确认后才能执行：{spec.name}",
                metadata=metadata,
                agent_id=agent_id,
                phase=phase,
                confirmed=confirmed,
            )
        return ToolPolicyDecision(
            allowed=True,
            metadata=metadata,
            agent_id=agent_id,
            phase=phase,
            confirmed=confirmed,
        )


def visible_tool_specs(
    specs: Sequence[ToolSpec], *, agent_id: str = HOST_AGENT
) -> list[ToolSpec]:
    """按调用 Agent 过滤可见工具；未登记元数据的工具不进入可见目录。"""
    result: list[ToolSpec] = []
    for spec in specs:
        metadata = metadata_for(spec.name)
        if metadata is None:
            continue
        if agent_id not in metadata.allowed_agents:
            continue
        result.append(spec)
    return result


def visible_tool_names(
    specs: Sequence[ToolSpec], *, agent_id: str = HOST_AGENT
) -> set[str]:
    return {spec.name for spec in visible_tool_specs(specs, agent_id=agent_id)}


def build_tool_catalog(
    specs: Sequence[ToolSpec], *, agent_id: str = HOST_AGENT
) -> list[dict[str, Any]]:
    """生成带权限元数据的工具目录（用于 LLM prompt / 调试与质量中台）。"""
    catalog: list[dict[str, Any]] = []
    for spec in visible_tool_specs(specs, agent_id=agent_id):
        entry = asdict(spec)
        metadata = metadata_for(spec.name)
        if metadata is not None:
            entry["policy"] = metadata.to_dict()
        catalog.append(entry)
    return catalog
