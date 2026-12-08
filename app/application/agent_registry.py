"""全平台智能体登记表。

所有会调用 LLM、或承担明确 Agent 角色的服务都必须在这里登记：
入口、调试端点、模型配置、输出预算与当前状态。新增 Agent 时先登记，
`tests/test_agent_registry.py` 会校验 ID 唯一、服务路径可导入、配置项存在。

设计原则：
- 这是“登记”，不是第二套运行时配置；模型与预算仍从 settings 读取。
- 三个模式的主 GM Agent 分开登记，便于按 CoC / DnD / Custom 单独统计。
- 确定性助手也登记（kind=deterministic），明确它们不消耗 token。
- 未实现的能力登记为 planned，避免“口头 Agent”游离在表外。
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any

from app.application.mode_agent import MODE_AGENT_CONFIGS
from app.config import settings

REGISTRY_VERSION = 1


@dataclass(frozen=True)
class AgentSpec:
    id: str
    name: str
    kind: str  # llm / hybrid / deterministic / tool / planned
    modes: tuple[str, ...]
    service: str
    entrypoints: tuple[str, ...]
    debug_endpoints: tuple[str, ...]
    model_setting: str | None = None
    max_tokens_settings: tuple[str, ...] = ()
    prompt_builder: str | None = None
    status: str = "active"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        # 独立模型配置为空时回退主模型，调试页显示“实际会用到的模型”。
        model = (
            getattr(settings, self.model_setting, None) or settings.deepseek_model
            if self.model_setting
            else None
        )
        budgets = {
            name: getattr(settings, name, None) for name in self.max_tokens_settings
        }
        return {
            "id": self.id,
            "name": self.name,
            "kind": self.kind,
            "modes": list(self.modes),
            "service": self.service,
            "entrypoints": list(self.entrypoints),
            "debug_endpoints": list(self.debug_endpoints),
            "model_setting": self.model_setting,
            "model": model,
            "max_tokens_settings": list(self.max_tokens_settings),
            "max_tokens": budgets,
            "prompt_builder": self.prompt_builder,
            "status": self.status,
            "notes": self.notes,
        }


def _gm_agent(mode: str) -> AgentSpec:
    config = MODE_AGENT_CONFIGS[mode]
    return AgentSpec(
        id=f"gm.{mode}",
        name=f"{config.label} 主 GM Agent",
        kind="llm",
        modes=(mode,),
        service="app.application.game_service:GameService",
        entrypoints=(
            "POST /api/v1/rooms/{id}/start",
            "POST /api/v1/rooms/{id}/actions",
            "POST /api/v1/rooms/{id}/answers",
        ),
        debug_endpoints=(
            "GET /api/v1/rooms/{id}/agent-trace",
            "GET /api/v1/rooms/{id}/snapshots",
            "GET /api/v1/rooms/{id}/diagnosis",
            "GET /api/v1/rooms/{id}/analytics",
        ),
        model_setting="deepseek_model",
        max_tokens_settings=(
            "llm_plan_max_tokens",
            "llm_narrate_max_tokens",
            "llm_start_max_tokens",
        ),
        prompt_builder="OpenAICompatibleClient.build_system_prompt_with_sections",
        notes="规划 + 叙事两阶段；上下文压缩、检索、工具网关、守秘人契约。",
    )


AGENT_REGISTRY: tuple[AgentSpec, ...] = (
    _gm_agent("coc"),
    _gm_agent("dnd"),
    _gm_agent("custom"),
    AgentSpec(
        id="character",
        name="角色创建 Agent",
        kind="llm",
        modes=("coc", "dnd", "custom"),
        service="app.application.character_agent_service:CharacterAgentService",
        entrypoints=("POST /api/v1/me/characters/chat",),
        debug_endpoints=("response.usage / response.meta",),
        model_setting="character_agent_model",
        max_tokens_settings=("llm_character_max_tokens",),
        prompt_builder="CharacterAgentService._build_system_prompt",
        notes="A2A 多轮；服务端按职业与预算重算技能，模型只给增量建议。",
    ),
    AgentSpec(
        id="story.generator",
        name="故事生成 Agent",
        kind="hybrid",
        modes=("coc", "dnd", "custom"),
        service="app.application.story_generator_service:StoryGeneratorService",
        entrypoints=(
            "POST /api/v1/rooms (draft)",
            "POST /api/v1/rooms/{id}/start (finalize)",
        ),
        debug_endpoints=("room.state_json.story_brief", "room.run_sheet_json"),
        model_setting="story_draft_model",
        max_tokens_settings=("llm_story_draft_max_tokens",),
        prompt_builder="StoryGeneratorService._draft_with_llm",
        notes="draft 由 LLM 润色；正式剧情图（节点/线索/结局）由确定性规则生成。",
    ),
    AgentSpec(
        id="story.prep",
        name="故事筹备 GM 助手",
        kind="deterministic",
        modes=("coc", "dnd", "custom"),
        service="app.application.story_prep_service:StoryPrepService",
        entrypoints=("POST /api/v1/rooms/{id}/story-chat",),
        debug_endpoints=("GET /api/v1/rooms/{id}/events",),
        notes="当前为确定性 P0，不调用 LLM；后续可接入故事 Agent。",
    ),
    AgentSpec(
        id="gm.assist",
        name="GM 辅助 Agent",
        kind="deterministic",
        modes=("coc", "dnd", "custom"),
        service="app.application.game_service:GameService.gm_assist",
        entrypoints=(
            "POST /api/v1/rooms/{id}/gm-assist",
            "POST /api/v1/rooms/{id}/gm-assist/send",
        ),
        debug_endpoints=("GET /api/v1/rooms/{id}/agent-trace",),
        notes="当前为确定性节点/NPC/暗线摘要；事件 author=story_assist。",
    ),
    AgentSpec(
        id="secret.thread",
        name="暗线私聊 Agent",
        kind="llm",
        modes=("coc",),
        service="app.application.secret_thread_service:SecretThreadService",
        entrypoints=("POST /api/v1/rooms/{id}/secret-threads/{thread_id}/reply",),
        debug_endpoints=(
            "response.usage / response.fallback",
            "GET /api/v1/rooms/{id}/agent-trace",
            "get_agent_job / agent_worker",
        ),
        model_setting="deepseek_model",
        max_tokens_settings=("llm_secret_max_tokens",),
        prompt_builder="SecretThreadService._call_llm",
        notes="独立私聊上下文；主 GM 只收到 public_safe_summary + effects。",
    ),
    AgentSpec(
        id="diagnosis",
        name="回合诊断器",
        kind="deterministic",
        modes=("coc", "dnd", "custom"),
        service="app.application.diagnosis_service:diagnose_snapshots",
        entrypoints=("GET /api/v1/rooms/{id}/diagnosis",),
        debug_endpoints=("GET /api/v1/rooms/{id}/snapshots",),
        notes="确定性规则诊断；LLM 诊断 Agent 尚未接入。",
    ),
    AgentSpec(
        id="avatar.generator",
        name="头像生成工具",
        kind="tool",
        modes=("coc", "dnd", "custom"),
        service="app.application.character_agent_service:CharacterAgentService._generate_avatar",
        entrypoints=("POST /api/v1/me/characters/chat (关键词触发)",),
        debug_endpoints=("response.tool_calls",),
        notes="确定性 SVG；真实生图后置。",
    ),
    AgentSpec(
        id="ai.player",
        name="AI 玩家行动 Agent",
        kind="planned",
        modes=("coc", "dnd", "custom"),
        service="",
        entrypoints=(),
        debug_endpoints=(),
        status="planned",
        notes="AI 座位/角色快照/地图 token 已有；行动循环未实现。",
    ),
)

AGENT_BY_ID = {spec.id: spec for spec in AGENT_REGISTRY}


def registry_payload() -> dict[str, Any]:
    return {
        "version": REGISTRY_VERSION,
        "count": len(AGENT_REGISTRY),
        "items": [spec.to_dict() for spec in AGENT_REGISTRY],
    }


def get_agent(agent_id: str) -> AgentSpec | None:
    return AGENT_BY_ID.get(agent_id)


def validate_registry() -> list[str]:
    """登记表自检：ID 唯一、服务可导入、配置项存在。"""
    issues: list[str] = []
    seen: set[str] = set()
    for spec in AGENT_REGISTRY:
        if spec.id in seen:
            issues.append(f"重复 Agent ID：{spec.id}")
        seen.add(spec.id)
        if spec.service:
            module_name, _, attr_path = spec.service.partition(":")
            attr_name, _, method = attr_path.partition(".")
            try:
                module = importlib.import_module(module_name)
                target = getattr(module, attr_name)
                if method:
                    getattr(target, method)
            except Exception as exc:  # noqa: BLE001 - 自检要覆盖导入错误
                issues.append(f"{spec.id} 服务不可导入：{spec.service}（{exc}）")
        if spec.model_setting and not hasattr(settings, spec.model_setting):
            issues.append(f"{spec.id} 模型配置不存在：{spec.model_setting}")
        for name in spec.max_tokens_settings:
            if not hasattr(settings, name):
                issues.append(f"{spec.id} token 配置不存在：{name}")
    return issues


def markdown_table() -> str:
    """生成文档用统计表；字段与 API 保持一致。"""
    lines = [
        "| ID | 名称 | 类型 | 模式 | 模型 | 输出预算 | 状态 | 调试入口 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for spec in AGENT_REGISTRY:
        budgets = ", ".join(
            f"{name.replace('llm_', '').replace('_max_tokens', '')}="
            f"{getattr(settings, name, '?')}"
            for name in spec.max_tokens_settings
        )
        model = (
            getattr(settings, spec.model_setting, "—") if spec.model_setting else "—"
        )
        debug = "<br>".join(spec.debug_endpoints) or "—"
        lines.append(
            f"| `{spec.id}` | {spec.name} | {spec.kind} | "
            f"{', '.join(spec.modes)} | `{model}` | {budgets or '—'} | "
            f"{spec.status} | {debug} |"
        )
    return "\n".join(lines)


__all__ = [
    "AGENT_REGISTRY",
    "AGENT_BY_ID",
    "AgentSpec",
    "REGISTRY_VERSION",
    "get_agent",
    "markdown_table",
    "registry_payload",
    "validate_registry",
]
