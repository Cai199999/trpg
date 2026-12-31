"""全平台层次注册表：层次化的单一真源。

规则：
1. 新增功能先 `python scripts/layers.py find <关键词>` 检索现有层；
2. 有对应层就并入该层，没有才在依赖位置新建层；
3. 每个层必须有可量化信号（可检测性），每个 app 模块必须归属至少一层；
4. 改完执行 `python scripts/layers.py render`，简图与 JSON 同步更新；
5. `pytest` 会校验模块覆盖与简图同步，未更新会失败。

本文件是注册表真源；`docs/architecture/PLATFORM_LAYERS.md` 和
`docs/architecture/layers.json` 都是由它生成，不要手改生成物。
"""

from __future__ import annotations

import fnmatch
import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
LAYER_VERSION = 1

# 层间主链路（用于 Mermaid）；新增非跨层节点时必须补一条边。
FLOW_EDGES: list[tuple[str, str]] = [
    ("L10", "L1"),
    ("L1", "L2"),
    ("L2", "L3"),
    ("L2", "L4"),
    ("L3", "L5"),
    ("L4", "L5"),
    ("L5", "L6"),
    ("L5", "L7"),
    ("L5", "L8"),
    ("L6", "L8"),
    ("L7", "L8"),
    ("L1", "L9"),
    ("L5", "L9"),
    ("L8", "L9"),
]

LAYERS: list[dict[str, Any]] = [
    {
        "id": "L1",
        "name": "入口、接口与账号",
        "purpose": "统一登录、账号/档案真源、HTTP/WS 契约与三模式入口反代",
        "module_patterns": [
            "app/main.py",
            "app/portal.py",
            "app/api/*.py",
            "app/application/auth_service.py",
            "app/application/profile_service.py",
            "app/domain/auth_context.py",
            "app/domain/errors.py",
            "app/domain/enums.py",
            "app/domain/views.py",
            "app/infrastructure/db/repositories/profile.py",
        ],
        "resources": ["app/static/index.html", "app/static/app.js"],
        "entrypoints": [
            "POST /api/v1/auth/register|login|demo",
            "GET /api/v1/me",
            "GET /api/v1/portal/modes",
            "WS /api/v1/ws",
        ],
        "depends_on": ["L9"],
        "signals": [
            {
                "id": "accounts",
                "name": "账号数",
                "source": "db:user.count",
                "unit": "个",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "profiles",
                "name": "档案数",
                "source": "db:profile.count",
                "unit": "个",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "mode_services",
                "name": "可用模式服务",
                "source": "runtime:mode_health",
                "unit": "个",
                "expect": {"op": ">=", "value": 1},
            },
        ],
        "tests": ["tests/test_auth.py", "tests/test_portal.py"],
    },
    {
        "id": "L2",
        "name": "大厅、房间与席位",
        "purpose": "匹配、建房、加入、角色库/房间快照、席位与房间状态机",
        "module_patterns": [
            "app/application/lobby_service.py",
            "app/application/room_service.py",
            "app/application/character_service.py",
            "app/domain/character_names.py",
            "app/application/warehouse_service.py",
            "app/application/map_service.py",
            "app/domain/room_state.py",
            "app/domain/play_mode.py",
            "app/domain/character_readiness.py",
            "app/domain/preset_pool.py",
            "app/infrastructure/db/repositories/lobby.py",
        ],
        "resources": [],
        "entrypoints": [
            "POST /api/v1/rooms",
            "POST /api/v1/rooms/{id}/join",
            "GET /api/v1/lobby/rooms",
        ],
        "depends_on": ["L1", "L3", "L9"],
        "signals": [
            {
                "id": "rooms_total",
                "name": "房间总数",
                "source": "db:room.count",
                "unit": "间",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "rooms_playing",
                "name": "进行中房间",
                "source": "db:room.status:playing",
                "unit": "间",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "members_total",
                "name": "席位成员",
                "source": "db:room_member.count",
                "unit": "个",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [
            "tests/test_lobby.py",
            "tests/test_match.py",
            "tests/test_room_limit.py",
            "tests/test_rooms_api.py",
            "tests/test_multiplayer.py",
            "tests/test_preset_pool_isolation.py",
        ],
    },
    {
        "id": "L3",
        "name": "规则、检定与角色卡",
        "purpose": "CoC / DnD / 自定义规则引擎、骰子、检定四态、技能与角色面板",
        "module_patterns": [
            "app/rulesets/*.py",
            "app/rulesets/*/*.py",
            "app/domain/rulesets/*.py",
            "app/domain/coc_skills.py",
            "app/domain/coc_intents.py",
            "app/domain/coc_madness.py",
            "app/domain/combat.py",
            "app/domain/mode_labels.py",
            "app/domain/ruleset_profiles.py",
            "app/domain/character_labels.py",
            "app/domain/character_theme.py",
            "app/domain/character_visibility.py",
            "app/domain/traits.py",
            "app/application/check_service.py",
            "app/application/ruleset_registry.py",
            "app/tools/dice.py",
        ],
        "resources": ["app/content/packs/*/manifest.json"],
        "entrypoints": ["工具 check / roll_dice / effect", "GET /api/v1/rulesets"],
        "depends_on": ["L2", "L9"],
        "signals": [
            {
                "id": "checks_total",
                "name": "检定次数",
                "source": "event:check.resolved",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "ruleset_count",
                "name": "规则集种类",
                "source": "db:room.ruleset_count",
                "unit": "种",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [
            "tests/test_check_service.py",
            "tests/test_dice.py",
            "tests/test_coc_skills.py",
            "tests/test_ruleset_registry.py",
            "tests/test_ruleset_v1.py",
            "tests/test_ruleset_capabilities.py",
            "tests/test_custom_declarative.py",
        ],
    },
    {
        "id": "L4",
        "name": "故事准备与内容包",
        "purpose": "故事 draft/final、标签目录、内容包与模块加载、关键节点实例化",
        "module_patterns": [
            "app/application/story_generator_service.py",
            "app/application/story_graph_builder_mixin.py",
            "app/application/story_prep_service.py",
            "app/application/title_agent_service.py",
            "app/application/prep_character_service.py",
            "app/application/story_blueprint_service.py",
            "app/application/story_pipeline_service.py",
            "app/application/story_prefetch_service.py",
            "app/application/story_stage_llm_service.py",
            "app/application/story_longform_service.py",
            "app/application/story_review_service.py",
            "app/application/story_service.py",
            "app/application/story_chain_job_service.py",
            "app/application/story_chain_quality_service.py",
            "app/domain/story_chain.py",
            "app/domain/story_blueprint.py",
            "app/domain/story_package.py",
            "app/domain/session_overlay.py",
            "app/domain/story_longform.py",
            "app/domain/story_inputs.py",
            "app/domain/prep_character.py",
            "app/domain/story_briefing.py",
            "app/domain/story_truth.py",
            "app/domain/story_depth.py",
            "app/domain/story_generation_gate.py",
            "app/domain/story_planning.py",
            "app/domain/story_foreshadow.py",
            "app/domain/prompt_layers.py",
            "app/application/catalog_service.py",
            "app/domain/content.py",
            "app/domain/tags.py",
            "app/infrastructure/content/loader.py",
            "app/infrastructure/db/repositories/catalog.py",
        ],
        "resources": ["app/content/packs", "app/content/*.json"],
        "entrypoints": [
            "POST /api/v1/story/draft",
            "POST /api/v1/rooms/{id}/story/finalize",
            "GET /api/v1/catalog",
        ],
        "depends_on": ["L2", "L9"],
        "signals": [
            {
                "id": "content_packs",
                "name": "内容包",
                "source": "static:content_packs",
                "unit": "个",
                "expect": {"op": ">=", "value": 3},
            },
            {
                "id": "story_finalized",
                "name": "正式故事数",
                "source": "event:story.finalized",
                "unit": "个",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [
            "tests/test_content_packs.py",
            "tests/test_tag_generation.py",
            "tests/test_story_instance.py",
            "tests/test_story_blueprint.py",
            "tests/test_room_character_and_title.py",
            "tests/test_story_pipeline.py",
            "tests/test_story_stage_llm.py",
            "tests/test_story_longform.py",
            "tests/test_p0_revision_batch.py",
            "tests/test_p2_content_depth.py",
            "tests/test_story_depth_architecture.py",
            "tests/test_story_planning_architecture.py",
            "tests/test_story_foreshadowing_lifecycle.py",
            "tests/test_story_review_architecture.py",
            "tests/test_prep_synopsis_and_recommendation.py",
            "tests/test_character_agent_persistence_and_ai.py",
        ],
    },
    {
        "id": "L5",
        "name": "对局编排、Agent 与工具",
        "purpose": (
            "start/act 主循环、上下文与记忆、LLM 规划/叙事、"
            "CoC 守秘人契约与失败前进、工具网关、暗线任务"
        ),
        "module_patterns": [
            "app/application/game_service.py",
            "app/application/game_checkpoint_scene_mixin.py",
            "app/application/game_item_channel_mixin.py",
            "app/application/game_ai_proposal_mixin.py",
            "app/application/game_narration_mixin.py",
            "app/application/kp_ooc_service.py",
            "app/application/host_plan_service.py",
            "app/application/turn_orchestrator.py",
            "app/application/narration_service.py",
            "app/application/node_resolution_service.py",
            "app/application/turn_settlement_service.py",
            "app/application/guidance_coordinator.py",
            "app/application/action_turn_service.py",
            "app/application/a2a_feedback_service.py",
            "app/application/item_agent_service.py",
            "app/application/item_settlement_service.py",
            "app/application/adventure_settlement_service.py",
            "app/application/trait_service.py",
            "app/application/effect_service.py",
            "app/domain/effects.py",
            "app/domain/item_visibility.py",
            "app/domain/narrative_keyframe.py",
            "app/domain/story_ledgers.py",
            "app/domain/story_blueprint.py",
            "app/application/context_service.py",
            "app/application/keeper_policy.py",
            "app/domain/npc_trust.py",
            "app/application/memory_service.py",
            "app/application/memory_reconciliation_service.py",
            "app/application/story_memory_service.py",
            "app/domain/story_memory.py",
            "app/domain/prompt_registry.py",
            "app/domain/prompt_context.py",
            "app/domain/trace.py",
            "app/domain/llm_budget.py",
            "app/domain/agent_collaboration.py",
            "app/application/budget_service.py",
            "app/application/trace_service.py",
            "app/application/agent_collaboration_service.py",
            "app/application/narration_guard.py",
            "app/application/narration_validator.py",
            "app/application/semantic_review_service.py",
            "app/application/prompt_metrics.py",
            "app/domain/token_budget.py",
            "app/application/mode_agent.py",
            "app/application/agent_registry.py",
            "app/application/mode_config.py",
            "app/application/retrieval_service.py",
            "app/application/secret_thread_service.py",
            "app/application/agent_job_service.py",
            "app/application/agent_runtime_service.py",
            "app/domain/agent_runtime.py",
            "app/application/character_agent_service.py",
            "app/application/character_agent_rules_mixin.py",
            "app/application/character_template_service.py",
            "app/application/ai_player_service.py",
            "app/application/ai_director_agent.py",
            "app/application/world_clock_service.py",
            "app/application/madness_service.py",
            "app/application/world_change_audit.py",
            "app/application/action_option_agent.py",
            "app/tools/registry.py",
            "app/tools/policy.py",
            "app/tools/plugins/*.py",
            "app/infrastructure/llm/*.py",
        ],
        "resources": [],
        "entrypoints": [
            "POST /api/v1/rooms/{id}/start",
            "POST /api/v1/rooms/{id}/actions",
            "工具网关 / agent_job worker",
        ],
        "depends_on": ["L3", "L4", "L9"],
        "signals": [
            {
                "id": "actions_total",
                "name": "玩家行动",
                "source": "db:interaction_event.action.count",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "llm_fallbacks",
                "name": "LLM 降级",
                "source": "event:llm.fallback",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "tool_failures",
                "name": "工具失败",
                "source": "event:agent.tool_call.failed",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "failure_forward_applied",
                "name": "失败前进代价",
                "source": "event:keeper.failure_forward",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "failure_cost_ratio",
                "name": "失败带代价比例",
                "source": "snapshot:failure_cost_ratio",
                "unit": "%",
                "expect": {"op": ">=", "value": 0.8},
            },
            {
                "id": "npc_talks",
                "name": "NPC 交涉",
                "source": "event:npc.talk",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [
            "tests/test_e2e_full_flow.py",
            "tests/test_context.py",
            "tests/test_story_memory.py",
            "tests/test_prompt_registry_contracts.py",
            "tests/test_trace_budget.py",
            "tests/test_agent_collaboration.py",
            "tests/test_roleplay_story_chain_policy.py",
            "tests/test_agent_job_scheduling.py",
            "tests/test_roleplay_story_chain_policy.py",
            "tests/test_tool_registry.py",
            "tests/test_tool_policy_plugins.py",
            "tests/test_secret_threads.py",
            "tests/test_agent_jobs.py",
            "tests/test_keeper_policy.py",
            "tests/test_npc_trust.py",
            "tests/test_prompt_metrics.py",
            "tests/test_action_lock.py",
            "tests/test_world_change.py",
            "tests/test_world_change_audit.py",
            "tests/test_action_options.py",
            "tests/test_narrative_keyframe.py",
            "tests/test_story_ledgers.py",
        ],
        "gaps": [
            "GameService 仍同时承担编排、引导触发、结算与快照写入，"
            "后续可按 L5/L6/L7 边界继续拆分。",
            "CoC 失败代价目前以时间与压力为主，尚未按失败类型分化。",
        ],
    },
    {
        "id": "L6",
        "name": "节点路由与结局",
        "purpose": "关键节点、条件/关键词/四态分支、线索与 flags、结局选择与语义可达性",
        "module_patterns": [
            "app/domain/story_graph.py",
            "app/domain/story_triggers.py",
            "app/application/reachability_service.py",
        ],
        "resources": [],
        "entrypoints": ["工具 resolve_node", "GET /rooms/{id}/snapshots 中的图检查"],
        "depends_on": ["L5"],
        "signals": [
            {
                "id": "nodes_resolved",
                "name": "节点结算",
                "source": "event:node.resolved",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "endings_reached",
                "name": "结局到达",
                "source": "event:ending.reached",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "blocked_ending_ratio",
                "name": "结局阻塞比例",
                "source": "snapshot:blocked_ending_ratio",
                "unit": "%",
                "expect": {"op": "<=", "value": 0.5},
            },
        ],
        "tests": [
            "tests/test_story_graph.py",
            "tests/test_secondary_nodes.py",
            "tests/test_version_lock.py",
        ],
        "gaps": [
            "结局阻塞比例只统计带 semantic_* 字段的新快照；旧房间会显示 n/a。",
        ],
    },
    {
        "id": "L7",
        "name": "意图、引导与重规划",
        "purpose": (
            "规则意图分类、五级引导、卡关耗尽信号、"
            "条件阻塞后的恢复路径节点化（recovery node，带确定代价）"
        ),
        "module_patterns": [
            "app/application/intent_classifier.py",
            "app/application/intent_classifier_llm.py",
            "app/application/intent_cluster_service.py",
            "app/application/intent_registry.py",
            "app/domain/intent_labels.py",
            "app/application/guide_policy.py",
            "app/application/replan_service.py",
            "app/application/dynamic_branch_service.py",
            "app/domain/dynamic_branch.py",
            "app/domain/narration_pacing.py",
            "app/domain/narrative_signals.py",
            "app/domain/choice_options.py",
            "app/domain/immersion_guard.py",
        ],
        "resources": [],
        "entrypoints": [
            "TurnSnapshot.intent_label / guide_* / replan_mode",
            "事件 hint.offered / guide.exhausted / replan.applied / "
            "recovery.node.created / story.branch.entered / story.branch.exited",
        ],
        "depends_on": ["L5", "L6"],
        "signals": [
            {
                "id": "hints_offered",
                "name": "提示发放",
                "source": "event:hint.offered",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "guide_exhausted",
                "name": "引导耗尽",
                "source": "event:guide.exhausted",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "replans_applied",
                "name": "重规划执行",
                "source": "event:replan.applied",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "recovery_nodes_created",
                "name": "恢复节点物化",
                "source": "event:recovery.node.created",
                "unit": "次",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "intent_other_ratio",
                "name": "未分类意图比例",
                "source": "snapshot:intent_other_ratio",
                "unit": "%",
                "expect": {"op": "<=", "value": 0.4},
            },
        ],
        "tests": [
            "tests/test_intent_and_guide.py",
            "tests/test_repeat_and_hints.py",
            "tests/test_replan_and_reachability.py",
            "tests/test_narrative_signals.py",
            "tests/test_runtime_dynamic_story.py",
        ],
        "gaps": [
            "意图仍是规则分类，复合行动只取最显著一类；重规划只在提示耗尽后触发。",
            "recovery 代价固定为时间与 scar；超过单房间节点上限后回退放宽既有边。",
        ],
    },
    {
        "id": "L8",
        "name": "观测、诊断与评测",
        "purpose": "事件回放、交互埋点、反馈、回合快照、只读诊断、E2E 与风格量化",
        "module_patterns": [
            "app/application/analytics_service.py",
            "app/application/feedback_experience_service.py",
            "app/application/dataset_export_service.py",
            "app/application/rag_usage_service.py",
            "app/application/rag_log_service.py",
            "app/domain/rag_log.py",
            "app/domain/rag_tuning.py",
            "app/application/a2a_metrics.py",
            "app/application/a2a_eval_service.py",
            "app/application/debug_snapshot.py",
            "app/application/diagnosis_service.py",
            "app/application/eval_service.py",
            "app/application/flywheel_service.py",
            "app/application/character_agent_eval.py",
            "app/domain/story_flywheel.py",
            "app/domain/agent_feedback.py",
            "app/domain/feedback_experience.py",
            "app/application/style_metrics.py",
            "app/application/story_eval_service.py",
            "app/application/story_gate_service.py",
            "app/application/story_judge_service.py",
            "app/application/kp_assist_quality_service.py",
            "app/domain/kp_assist_rubric.py",
            "app/application/narrative_platform.py",
            "app/application/narrative_eval_platform.py",
            "app/application/narrative_rewrite_platform.py",
            "app/application/narrative_job_service.py",
            "app/application/narrative_experience_service.py",
            "app/application/narrative_regression_service.py",
            "app/application/narrative_playtest_service.py",
            "app/application/story_consistency_service.py",
            "app/application/semantic_review_platform.py",
            "app/application/other_eval_platform.py",
            "app/application/narrative_data_platform.py",
            "app/application/non_narrative_eval_platform.py",
            "app/application/ui_e2e_service.py",
            "app/application/quality_tuning_service.py",
            "app/application/flywheel_calibration_service.py",
            "app/application/llm_usage_service.py",
            "app/application/branch_eval_platform.py",
            "app/application/story_chain_eval_platform.py",
            "app/application/quality_experiment_service.py",
            "app/application/llmops_service.py",
            "app/application/streaming_metrics_service.py",
            "app/domain/llmops.py",
            "app/domain/narrative_quality_platform.py",
        ],
        "resources": [],
        "entrypoints": [
            "GET /api/v1/rooms/{id}/analytics",
            "GET /api/v1/rooms/{id}/snapshots",
            "GET /api/v1/rooms/{id}/diagnosis",
            "GET /api/v1/rooms/{id}/agent-trace",
            "POST /api/v1/quality-platform/evaluations",
            "POST /api/v1/quality-platform/evaluations/{id}/rewrite",
            "GET /api/v1/quality-platform/summary",
            "GET /api/v1/quality-platform/llm-usage",
            "GET /api/v1/quality-platform/agent-jobs",
            "POST /api/v1/quality-platform/agent-jobs/{job_id}/cancel",
            "GET /api/v1/quality-platform/rag-logs",
            "GET /api/v1/quality-platform/rag-logs/{log_id}",
            "POST /api/v1/quality-platform/rag-logs/{log_id}/replay",
            "POST /api/v1/quality-platform/branch-evaluations",
            "POST /api/v1/quality-platform/story-chain-evaluations",
            "GET /api/v1/quality-platform/story-chain-evaluations",
            "GET /api/v1/quality-platform/non-narrative-evaluations",
            "POST /api/v1/quality-platform/e2e/run",
            "POST /api/v1/quality-platform/tuning/analyze",
            "POST /api/v1/quality-platform/tuning/apply",
            "POST /api/v1/quality-platform/experiments/ab-compare",
            "GET /api/v1/quality-platform/experiments/assignment",
            "POST /api/v1/quality-platform/experiences/auto-promote",
            "POST /api/v1/quality-platform/story-chain-evaluations/rooms/{id}",
            "GET /api/v1/quality-platform/other-evaluations",
            "GET /api/v1/quality-platform/experiences/active-context",
            "POST /api/v1/quality-platform/experiences",
            "POST /api/v1/quality-platform/regressions",
            "POST /api/v1/quality-platform/experiences/rollout",
            "POST /api/v1/quality-platform/regression-suites",
            "GET /api/v1/quality-platform/regression-suites",
            "POST /api/v1/quality-platform/regression-runs",
            "GET /api/v1/quality-platform/regression-runs",
            "GET /api/v1/quality-platform/regression-runs/{id}",
            "POST /api/v1/quality-platform/regression-runs/{id}/execute",
            "GET /api/v1/quality-platform/calibration/export",
            "POST /api/v1/quality-platform/jobs",
            "GET /api/v1/quality-platform/jobs/{id}",
            "GET /api/v1/quality-platform/trends",
            "GET /api/v1/quality-platform/evaluations/{id}/diff",
            "PATCH /api/v1/quality-platform/experiences/{id}",
            "GET /api/v1/quality-platform/subplatforms",
            "GET /api/v1/quality-platform/experiences",
            "POST /api/v1/quality-platform/llmops/datasets",
            "POST /api/v1/quality-platform/llmops/baselines",
            "POST /api/v1/quality-platform/llmops/rubric-calibrations",
            "POST /api/v1/quality-platform/llmops/canaries",
            "POST /api/v1/quality-platform/llmops/eval-jobs",
            "POST /api/v1/quality-platform/llmops/threshold-reviews",
            "GET /api/v1/quality-platform/first-token",
        ],
        "depends_on": ["L5", "L6", "L7", "L9"],
        "signals": [
            {
                "id": "snapshots",
                "name": "回合快照",
                "source": "db:turn_snapshot.count",
                "unit": "条",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "interactions",
                "name": "交互埋点",
                "source": "db:interaction_event.count",
                "unit": "条",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "feedback",
                "name": "反馈评分",
                "source": "db:feedback.count",
                "unit": "条",
                "expect": {"op": ">=", "value": 0},
            },
            {
                "id": "golden_sources",
                "name": "真实 CoC 黄金来源",
                "source": "static:golden_sources",
                "unit": "个",
                "expect": {"op": ">=", "value": 3},
            },
            {
                "id": "prompt_budget_samples",
                "name": "Prompt 分段预算样本",
                "source": "snapshot:prompt_sections_samples",
                "unit": "条",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [
            "tests/test_analytics.py",
            "tests/test_debug_snapshot.py",
            "tests/test_rag_log.py",
            "tests/test_rag_tuning.py",
            "tests/test_diagnosis.py",
            "tests/test_eval_harness.py",
            "tests/test_gm_mode.py",
            "tests/test_coc_golden.py",
            "tests/test_story_eval.py",
            "tests/test_story_golden.py",
            "tests/test_world_response_probe.py",
            "tests/test_story_judge.py",
            "tests/test_kp_assist_quality.py",
            "tests/test_judge_calibration.py",
            "tests/test_judge_review_page.py",
            "tests/test_story_gates.py",
            "tests/test_narrative_quality_platform.py",
            "tests/test_narrative_regression_longrun.py",
            "tests/test_llmops_automation.py",
            "tests/test_first_token_metrics.py",
        ],
        "gaps": [
            "诊断目前按请求实时计算，不落诊断历史；跨局趋势仍靠 E2E 报告。",
            "叙事质量中台 Phase 1–4 已落评测/数据子中台、自动改写复评、故事 gate、趋势/diff/经验治理、持久化任务队列与跨故事回归长跑（含留出门禁）；人工校准页与界面化回归面板在后续阶段。",
        ],
    },
    {
        "id": "L9",
        "name": "持久化、迁移与运行时",
        "purpose": "SQLAlchemy 模型/仓储/事务、Alembic 迁移、配置与本地一键启动",
        "module_patterns": [
            "app/config.py",
            "app/infrastructure/db/*.py",
            "app/infrastructure/db/repositories/*.py",
            "app/infrastructure/__init__.py",
        ],
        "resources": [
            "migrations/versions",
            "migrations/defaults.py",
            "scripts/dev_up.py",
            "scripts/run_*.py",
            "scripts/mysql_migrate.py",
            "scripts/mysql_backup.py",
        ],
        "entrypoints": ["db_session()", "alembic upgrade head", "scripts/dev_up.py"],
        "depends_on": [],
        "signals": [
            {
                "id": "tables",
                "name": "数据表",
                "source": "static:tables",
                "unit": "张",
                "expect": {"op": ">=", "value": 10},
            },
            {
                "id": "migrations",
                "name": "迁移版本",
                "source": "static:migrations",
                "unit": "个",
                "expect": {"op": ">=", "value": 1},
            },
            {
                "id": "db_size_mb",
                "name": "数据库体积",
                "source": "static:db_size_mb",
                "unit": "MB",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [
            "tests/test_migrations.py",
            "tests/test_api_contracts.py",
            "tests/test_mysql_readiness.py",
            "tests/test_mysql_integration.py",
            "tests/test_narration_nouns.py",
        ],
        "gaps": [
            "MySQL 驱动、连接池、四库拓扑与迁移默认值已完成；行锁/事件序号并发压测仍待做。",
            "测试、CI、验收脚本与运行时已统一 MySQL 且禁止 SQLite 回退。",
        ],
    },
    {
        "id": "L10",
        "name": "客户端呈现与交互",
        "purpose": "大厅/房间/角色/地图/骰子/笔记本的前端界面与客户侧计时",
        "module_patterns": [],
        "resources": ["app/static", "app/static/images"],
        "entrypoints": ["浏览器 http://127.0.0.1:8900", "WS 房间事件流"],
        "depends_on": ["L1"],
        "signals": [
            {
                "id": "static_files",
                "name": "前端资源",
                "source": "static:static_files",
                "unit": "个",
                "expect": {"op": ">=", "value": 1},
            },
            {
                "id": "client_events",
                "name": "客户端决策耗时上报",
                "source": "db:interaction_event.client_ms.count",
                "unit": "条",
                "expect": {"op": ">=", "value": 0},
            },
        ],
        "tests": [],
        "verification": "浏览器手工验收；后续补 Playwright 截图与交互回归。",
        "gaps": [
            "前端只有资源存在性与客户端耗时上报，缺自动化 UI 回归。",
        ],
    },
    {
        "id": "L11",
        "name": "质量、治理与可检测性",
        "purpose": "层注册表、模块覆盖、简图同步、量化状态页、pytest 与 E2E 验收",
        "module_patterns": ["app/application/platform_layers.py"],
        "resources": [
            "docs/architecture",
            "scripts/layers.py",
            "tests/test_layers.py",
        ],
        "entrypoints": [
            "python scripts/layers.py check",
            "python scripts/layers.py find <关键词>",
            "python scripts/layers.py status --write",
            "pytest tests/test_layers.py",
        ],
        "depends_on": [],
        "cross_cutting": True,
        "signals": [
            {
                "id": "app_modules",
                "name": "应用模块",
                "source": "static:app_modules",
                "unit": "个",
                "expect": {"op": ">=", "value": 1},
            },
            {
                "id": "mapped_module_ratio",
                "name": "模块归属率",
                "source": "static:mapped_ratio",
                "unit": "%",
                "expect": {"op": ">=", "value": 0.999},
            },
            {
                "id": "layers_with_signals",
                "name": "有信号的层",
                "source": "static:layers_with_signals",
                "unit": "层",
                "expect": {"op": ">=", "value": 1},
            },
            {
                "id": "tests_total",
                "name": "测试文件",
                "source": "static:test_files",
                "unit": "个",
                "expect": {"op": ">=", "value": 1},
            },
            {
                "id": "tests_passed",
                "name": "最近测试通过数",
                "source": "pytest:passed",
                "unit": "个",
                "expect": {"op": ">=", "value": 1},
            },
        ],
        "tests": ["tests/test_layers.py"],
    },
]


def layer_by_id(layer_id: str) -> dict[str, Any] | None:
    return next((layer for layer in LAYERS if layer["id"] == layer_id), None)


def iter_app_modules(root: Path | None = None) -> list[str]:
    base = (root or ROOT) / "app"
    return sorted(
        str(path.relative_to(root or ROOT))
        for path in base.rglob("*.py")
        if path.name != "__init__.py"
    )


def layers_for_path(path: str) -> list[str]:
    matches: list[str] = []
    for layer in LAYERS:
        if any(fnmatch.fnmatch(path, pattern) for pattern in layer["module_patterns"]):
            matches.append(layer["id"])
    return matches


def _test_files(pattern: str, root: Path) -> list[Path]:
    return sorted(root.glob(pattern))


def validate_registry(root: Path | None = None) -> list[str]:
    """返回注册表问题；空列表表示通过。"""
    root = root or ROOT
    issues: list[str] = []

    ids = [layer["id"] for layer in LAYERS]
    if len(ids) != len(set(ids)):
        issues.append("层 id 重复")

    signal_ids: list[str] = []
    for layer in LAYERS:
        layer_id = layer["id"]
        for key in ("name", "purpose"):
            if not str(layer.get(key) or "").strip():
                issues.append(f"{layer_id} 缺少 {key}")
        if (
            not layer.get("module_patterns")
            and not layer.get("resources")
            and not layer.get("cross_cutting")
        ):
            issues.append(f"{layer_id} 没有任何 module_patterns/resources")
        if not layer.get("signals"):
            issues.append(f"{layer_id} 没有可量化信号")
        for signal in layer.get("signals") or []:
            signal_id = str(signal.get("id") or "")
            if not signal_id:
                issues.append(f"{layer_id} 存在无 id 的信号")
            elif signal_id in signal_ids:
                issues.append(f"信号 id 重复：{signal_id}")
            else:
                signal_ids.append(signal_id)
            for key in ("name", "source"):
                if not str(signal.get(key) or "").strip():
                    issues.append(f"{layer_id}/{signal_id} 缺少 {key}")
        if not layer.get("tests") and not layer.get("verification"):
            issues.append(f"{layer_id} 既没有测试也没有验收说明")
        for pattern in layer.get("tests") or []:
            if not _test_files(pattern, root):
                issues.append(f"{layer_id} 测试路径不存在：{pattern}")
        for dependency in layer.get("depends_on") or []:
            if dependency not in ids:
                issues.append(f"{layer_id} 依赖了不存在的层 {dependency}")

    covered: set[str] = set()
    for path in iter_app_modules(root):
        matches = layers_for_path(path)
        if not matches:
            issues.append(f"模块未归属任何层：{path}")
        covered.update(matches)

    edge_nodes = {node for edge in FLOW_EDGES for node in edge}
    for layer in LAYERS:
        if not layer.get("cross_cutting") and layer["id"] not in edge_nodes:
            issues.append(f"{layer['id']} 没有出现在 FLOW_EDGES 主链路中")

    doc_path = root / "docs" / "architecture" / "PLATFORM_LAYERS.md"
    if not doc_path.exists():
        issues.append("缺少 docs/architecture/PLATFORM_LAYERS.md，请运行 render")
    else:
        expected = render_markdown()
        if doc_path.read_text(encoding="utf-8") != expected:
            issues.append("简图未同步，请运行 python scripts/layers.py render")

    return issues


def find_layers(keyword: str) -> list[dict[str, Any]]:
    """按关键词检索层；输出命中字段，供“先检索再并入/新建”使用。"""
    needle = (keyword or "").strip().lower()
    if not needle:
        return []
    results: list[dict[str, Any]] = []
    for layer in LAYERS:
        score = 0
        matched: list[str] = []
        if needle in layer["id"].lower() or needle in layer["name"].lower():
            score += 5
            matched.append("name")
        if needle in str(layer.get("purpose") or "").lower():
            score += 3
            matched.append("purpose")
        for signal in layer.get("signals") or []:
            haystack = f"{signal.get('id')} {signal.get('name')} {signal.get('source')}"
            if needle in haystack.lower():
                score += 2
                matched.append(f"signal:{signal.get('id')}")
        for pattern in layer.get("module_patterns") or []:
            if needle in pattern.lower():
                score += 2
                matched.append(f"module:{pattern}")
        for entry in layer.get("entrypoints") or []:
            if needle in entry.lower():
                score += 1
                matched.append("entrypoint")
        if score:
            results.append(
                {
                    "layer": layer["id"],
                    "name": layer["name"],
                    "score": score,
                    "matched": sorted(set(matched)),
                }
            )
    return sorted(results, key=lambda item: (-item["score"], item["layer"]))


def registry_payload() -> dict[str, Any]:
    return {
        "version": LAYER_VERSION,
        "maintenance": {
            "find": "python scripts/layers.py find <关键词>",
            "render": "python scripts/layers.py render",
            "check": "python scripts/layers.py check",
            "status": "python scripts/layers.py status --write",
            "rules": [
                "新功能先检索现有层；有则并入，没有才新建层。",
                "每层必须有可量化信号与测试/验收说明。",
                "每次修改后重新渲染简图；pytest 会校验同步。",
            ],
        },
        "layers": LAYERS,
        "flow_edges": FLOW_EDGES,
    }


def _mermaid() -> str:
    lines = ["flowchart TD"]
    for layer in LAYERS:
        shape = (
            f'{layer["id"]}(["{layer["id"]} {layer["name"]}<br/>跨层治理"])'
            if layer.get("cross_cutting")
            else f'{layer["id"]}["{layer["id"]} {layer["name"]}"]'
        )
        lines.append(f"  {shape}")
    for source, target in FLOW_EDGES:
        lines.append(f"  {source} --> {target}")
    lines.append("  L11 -.校验/度量.-> L1")
    lines.append("  L11 -.校验/度量.-> L5")
    lines.append("  L11 -.校验/度量.-> L8")
    return "\n".join(lines)


def _cell(value: Any) -> str:
    """Markdown 表格单元格转义，避免接口里的 | 把列拆坏。"""
    return str(value).replace("|", "\\|")


def _signals_table(layer: dict[str, Any]) -> str:
    rows = []
    for signal in layer.get("signals") or []:
        expect = signal.get("expect") or {}
        target = (
            f'{expect.get("op", "")} {expect.get("value", "")}'.strip()
            if expect
            else "观察"
        )
        rows.append(
            f"| `{_cell(signal['id'])}` | {_cell(signal['name'])} | "
            f"`{_cell(signal['source'])}` | {_cell(target)} |"
        )
    return "\n".join(rows) or "| - | - | - | - |"


def render_markdown() -> str:
    lines = [
        "# trpg-agent 全平台层次简图",
        "",
        "> 本文件由 `python scripts/layers.py render` 从",
        "> `app/application/platform_layers.py` 生成，请勿手改。",
        "",
        "## 维护规则",
        "",
        "1. 新功能先 `python scripts/layers.py find <关键词>` 检索现有层。",
        "2. 有对应层就并入；没有才在依赖位置新建层，并补信号、测试/验收说明。",
        "3. 每次修改后执行 `render`；`pytest` 会校验模块归属与简图同步。",
        "4. 可量化状态由 `status --write` 生成到 `LAYERS_STATUS.md`。",
        "",
        "## 全链路简图",
        "",
        "```mermaid",
        _mermaid(),
        "```",
        "",
        "端到端主链路：**L10 客户端 → L1 入口 → L2 大厅 → L3 规则 / L4 故事 → "
        "L5 编排 → L6 节点 / L7 引导 → L8 观测 → L9 持久化**；"
        "L11 跨层校验与度量。",
        "",
        "## 层职责",
        "",
        "| 层 | 名称 | 职责 | 关键模块/资源 | 入口 | 依赖 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for layer in LAYERS:
        modules = layer.get("module_patterns") or layer.get("resources") or []
        module_text = "<br/>".join(f"`{item}`" for item in modules[:6]) or "-"
        entries = "<br/>".join(layer.get("entrypoints") or []) or "-"
        deps = ", ".join(layer.get("depends_on") or []) or "-"
        lines.append(
            f"| {layer['id']} | {_cell(layer['name'])} | {_cell(layer['purpose'])} | "
            f"{_cell(module_text)} | {_cell(entries)} | {_cell(deps)} |"
        )
    lines.extend(["", "## 每层可量化信号", ""])
    for layer in LAYERS:
        lines.extend(
            [
                f"### {layer['id']} {layer['name']}",
                "",
                "| 信号 | 名称 | 来源 | 目标 |",
                "| --- | --- | --- | --- |",
                _signals_table(layer),
                "",
            ]
        )
    lines.extend(["## 已知缺口（自检）", ""])
    gap_rows = [
        f"| {layer['id']} | {_cell(gap)} |"
        for layer in LAYERS
        for gap in layer.get("gaps") or []
    ]
    if gap_rows:
        lines.extend(["| 层 | 缺口 |", "| --- | --- |", *gap_rows, ""])
    else:
        lines.extend(["- 暂无登记缺口。", ""])
    lines.extend(
        [
            "## 现状自检",
            "",
            "- 模块归属、层完整性、简图同步由 `python scripts/layers.py check` 校验。",
            "- 最近一次运行结果见 `docs/architecture/LAYERS_STATUS.md`。",
            "- 任一 app 模块未归属、任一层缺信号、简图未重渲染，`pytest` 都会失败。",
            "",
        ]
    )
    return "\n".join(lines)


def export_json() -> str:
    return json.dumps(registry_payload(), ensure_ascii=False, indent=2) + "\n"
