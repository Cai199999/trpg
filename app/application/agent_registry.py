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
from app.domain.mode_labels import master_label_for_slot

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
    flywheel_scope: str = ""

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
            "flywheel_scope": self.flywheel_scope,
        }


def _gm_agent(mode: str) -> AgentSpec:
    config = MODE_AGENT_CONFIGS[mode]
    return AgentSpec(
        id=f"gm.{mode}",
        name=f"对局主持 Agent（{config.label} {master_label_for_slot(mode)}）",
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
        notes=(
            "开局后主持对局：规划 + 叙事两阶段、上下文压缩、检索、工具网关、"
            "守秘人契约；不负责开局前故事生成。"
        ),
        flywheel_scope="host_agent",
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
        id="action.options",
        name="辅助行动选项 Agent",
        kind="llm",
        modes=("coc", "dnd", "custom"),
        service="app.application.action_option_agent:ActionOptionAgent",
        entrypoints=(
            "POST /api/v1/rooms/{id}/start",
            "POST /api/v1/rooms/{id}/actions",
            "POST /api/v1/rooms/{id}/actions/stream",
        ),
        debug_endpoints=(
            "GET /api/v1/rooms/{id}（state.action_options）",
            "settings.action_option_agent_enabled / action_option_prefetch_enabled",
        ),
        model_setting="action_option_model",
        max_tokens_settings=("action_option_max_tokens",),
        prompt_builder="ActionOptionAgent._generate_with_llm",
        notes=(
            "读取可见节点/线索/NPC/道具/检定状态与当前叙事生成最多 3 个结构化行动提示；"
            "后台预热并按叙事+可见状态缓存；失败返回空，不影响主回合；"
            "调用用量写入 llm_usage_record（purpose=action_option）。"
        ),
    ),
    AgentSpec(
        id="branch.agent",
        name="动态分支 Agent",
        kind="llm",
        modes=("coc", "dnd", "custom"),
        service="app.application.dynamic_branch_service:DynamicBranchService",
        entrypoints=(
            "resolve_node(dynamic_node) 触发动态分支（mode=return）",
            "POST /api/v1/rooms/{id}/branches/fork|end|rollback（新走向 fork/ending）",
            "propose_story_chain（主持触发，异步 AgentJob story_chain_generate）",
            "story.branch.entered / story.node.generated / story.branch.fact.authorized / story.branch.exited / story.chain.*",
        ),
        debug_endpoints=(
            "GET /api/v1/rooms/{id}（state.dynamic_branch）",
            "GET /api/v1/quality-platform/llm-usage?ref_type=dynamic_branch",
        ),
        model_setting="branch_agent_model",
        max_tokens_settings=("branch_agent_max_tokens",),
        prompt_builder="DynamicBranchService.build_branch_messages",
        notes=(
            "同一 DynamicBranchService 按运行模式工作：return 生成临时侧场景并回到主线；"
            "fork/ending 作为故事链路层（StoryChain）的新链直接生成（不分段）："
            "记录链树 parent/depth，按需续写节点与受控分支事实/线索，可收束为新的 generated 结局，"
            "原主线未走节点归档为 archived_path，支持新走向上嵌套子链与回滚恢复父链；"
            "玩法模式（调查/饰演）决定角色信息可见性，不可见时对所有 LLM 全程不注入；"
            "生成/收束自动经过故事链路质量审查（占位/泄密/分支事实授权/branch_eval 硬门槛与 rubric）；"
            "主持触发走 propose_story_chain 异步任务，不阻塞当前回合；"
            "不修改 case_facts/既有线索/结局/NPC 秘密；用量写入 llm_usage_record"
            "（purpose=branch_agent:plan|continue|ending|summary）。"
        ),
        flywheel_scope="branch_agent",
    ),
    AgentSpec(
        id="item.agent",
        name="道具 Agent",
        kind="llm",
        modes=("coc", "dnd", "custom"),
        service="app.application.item_agent_service:ItemAgentService",
        entrypoints=(
            "POST /api/v1/rooms/{id}/actions（工具 item_agent_create）",
            "A2AEvalService.run(item_agent_executor)",
        ),
        debug_endpoints=(
            "GET /api/v1/rooms/{id}/agent-trace",
            "GET /api/v1/rooms/{id}/snapshots（tool_calls）",
            "GET /api/v1/rooms/{id}/a2a-metrics",
        ),
        model_setting="item_agent_model",
        max_tokens_settings=("item_agent_max_tokens",),
        prompt_builder="ItemAgentService._generate_with_llm",
        notes=(
            "把对局主持 Agent 的道具请求转成结构化模板；schema/注入校验，"
            "失败重试一次后回退确定性模板；A2A requested/responded/feedback 落事件。"
        ),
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
        notes=(
            "只负责开局前故事生成：draft/润色、Blueprint、场景卡、节点、线索与结局；"
            "不参与开局后主持或对局工具调用。"
        ),
        flywheel_scope="story_agent",
    ),
    AgentSpec(
        id="story.prep",
        name="故事筹备助手（生成侧）",
        kind="hybrid",
        modes=("coc", "dnd", "custom"),
        service="app.application.story_prep_service:StoryPrepService",
        entrypoints=("POST /api/v1/rooms/{id}/story-chat",),
        debug_endpoints=("GET /api/v1/rooms/{id}/events",),
        model_setting="story_prep_model",
        max_tokens_settings=("story_prep_max_tokens",),
        prompt_builder="OpenAICompatibleClient.build_system_prompt_with_sections(phase=story_prep)",
        notes=(
            "故事生成侧的 LLM 筹备助手（真实模型启用；mock/失败显式回退确定性摘要）；"
            "只做筹备回复与方向建议，不承担开局后对局主持。"
        ),
        flywheel_scope="story_agent",
    ),
    AgentSpec(
        id="gm.assist",
        name="主持辅助 Agent",
        kind="llm",
        modes=("coc", "dnd", "custom"),
        service="app.application.game_service:GameService.gm_assist",
        entrypoints=(
            "POST /api/v1/rooms/{id}/gm-assist",
            "POST /api/v1/rooms/{id}/gm-assist/send",
        ),
        debug_endpoints=("GET /api/v1/rooms/{id}/agent-trace",),
        model_setting="gm_assist_model",
        max_tokens_settings=("gm_assist_max_tokens",),
        prompt_builder="OpenAICompatibleClient._phase_instruction(phase=gm_assist)",
        notes=(
            "真人主持的 AI 辅助建议（P4-1 已升级为真实 LLM，失败显式降级）；"
            "独立于故事生成 Agent 与对局主持主循环。"
        ),
        flywheel_scope="kp_agent",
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
        id="ai.director",
        name="AI 同伴调度 Agent",
        kind="hybrid",
        modes=("coc", "dnd", "custom"),
        service="app.application.ai_director_agent:AIDirectorAgent",
        entrypoints=(
            "POST /api/v1/rooms/{id}/start（开局自我介绍编排）",
            "AIPlayerWorker 故事输出后调度意见/提议",
            "POST /api/v1/rooms/{id}/discussion（讨论区对全体发言）",
        ),
        debug_endpoints=(
            "GET /api/v1/rooms/{id}（state.ai_intro）",
            "GET /api/v1/rooms/{id}/events（phase=intro/discussion 的 room.chat）",
        ),
        model_setting="ai_director_model",
        max_tokens_settings=("ai_director_max_tokens",),
        prompt_builder="AIDirectorAgent._llm_choose",
        notes=(
            "只接收公开叙事、公开讨论与角色公开档案；决定开局介绍顺序和后续发言角色。"
            "不接触暗线、GM 真相或其他角色私密信息；无独立 trace 落库。"
        ),
    ),
    AgentSpec(
        id="ai.player",
        name="AI 玩家行动 Agent",
        kind="llm",
        modes=("coc", "dnd", "custom"),
        service="app.application.ai_player_service:AIPlayerService",
        entrypoints=(
            "POST /api/v1/rooms/{id}/ai-actions",
            "AIPlayerWorker 自动提议（AI 座位）",
            "POST /api/v1/rooms/{id}/ai-proposals/{proposal_id}/accept|reject",
            "POST /api/v1/rooms/{id}/chat（AI 角色回复）",
        ),
        debug_endpoints=(
            "POST /api/v1/rooms/{id}/ai-actions（响应 proposal_id/status）",
            "GET /api/v1/rooms/{id}（state.ai_proposals）",
            "GET /api/v1/rooms/{id}/events（room.chat 提议字段）",
        ),
        model_setting="ai_player_model",
        max_tokens_settings=(
            "ai_player_max_tokens",
            "ai_player_action_max_tokens",
            "ai_player_vote_max_tokens",
        ),
        prompt_builder="AIPlayerService._generate_turn",
        notes=(
            "由 ai.director 调度；每个角色 Agent 独立上下文，只知道自己角色资料与公开桌面信息；"
            "只提出玩家行动/发言提议，不直接改写状态；模型失败回退确定性保守行动。"
        ),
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
