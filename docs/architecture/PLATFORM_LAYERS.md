# trpg-agent 全平台层次简图

> 本文件由 `python scripts/layers.py render` 从
> `app/application/platform_layers.py` 生成，请勿手改。

## 维护规则

1. 新功能先 `python scripts/layers.py find <关键词>` 检索现有层。
2. 有对应层就并入；没有才在依赖位置新建层，并补信号、测试/验收说明。
3. 每次修改后执行 `render`；`pytest` 会校验模块归属与简图同步。
4. 可量化状态由 `status --write` 生成到 `LAYERS_STATUS.md`。

## 全链路简图

```mermaid
flowchart TD
  L1["L1 入口、接口与账号"]
  L2["L2 大厅、房间与席位"]
  L3["L3 规则、检定与角色卡"]
  L4["L4 故事准备与内容包"]
  L5["L5 对局编排、Agent 与工具"]
  L6["L6 节点路由与结局"]
  L7["L7 意图、引导与重规划"]
  L8["L8 观测、诊断与评测"]
  L9["L9 持久化、迁移与运行时"]
  L10["L10 客户端呈现与交互"]
  L11(["L11 质量、治理与可检测性<br/>跨层治理"])
  L10 --> L1
  L1 --> L2
  L2 --> L3
  L2 --> L4
  L3 --> L5
  L4 --> L5
  L5 --> L6
  L5 --> L7
  L5 --> L8
  L6 --> L8
  L7 --> L8
  L1 --> L9
  L5 --> L9
  L8 --> L9
  L11 -.校验/度量.-> L1
  L11 -.校验/度量.-> L5
  L11 -.校验/度量.-> L8
```

端到端主链路：**L10 客户端 → L1 入口 → L2 大厅 → L3 规则 / L4 故事 → L5 编排 → L6 节点 / L7 引导 → L8 观测 → L9 持久化**；L11 跨层校验与度量。

## 层职责

| 层 | 名称 | 职责 | 关键模块/资源 | 入口 | 依赖 |
| --- | --- | --- | --- | --- | --- |
| L1 | 入口、接口与账号 | 统一登录、账号/档案真源、HTTP/WS 契约与三模式入口反代 | `app/main.py`<br/>`app/portal.py`<br/>`app/api/*.py`<br/>`app/application/auth_service.py`<br/>`app/application/profile_service.py`<br/>`app/domain/auth_context.py` | POST /api/v1/auth/register\|login\|demo<br/>GET /api/v1/me<br/>GET /api/v1/portal/modes<br/>WS /api/v1/ws | L9 |
| L2 | 大厅、房间与席位 | 匹配、建房、加入、角色库/房间快照、席位与房间状态机 | `app/application/lobby_service.py`<br/>`app/application/room_service.py`<br/>`app/application/character_service.py`<br/>`app/domain/character_names.py`<br/>`app/application/warehouse_service.py`<br/>`app/application/map_service.py` | POST /api/v1/rooms<br/>POST /api/v1/rooms/{id}/join<br/>GET /api/v1/lobby/rooms | L1, L3, L9 |
| L3 | 规则、检定与角色卡 | CoC / DnD / 自定义规则引擎、骰子、检定四态、技能与角色面板 | `app/rulesets/*.py`<br/>`app/rulesets/*/*.py`<br/>`app/domain/rulesets/*.py`<br/>`app/domain/coc_skills.py`<br/>`app/domain/coc_intents.py`<br/>`app/domain/coc_madness.py` | 工具 check / roll_dice / effect<br/>GET /api/v1/rulesets | L2, L9 |
| L4 | 故事准备与内容包 | 故事 draft/final、标签目录、内容包与模块加载、关键节点实例化 | `app/application/story_generator_service.py`<br/>`app/application/story_graph_builder_mixin.py`<br/>`app/application/story_prep_service.py`<br/>`app/application/title_agent_service.py`<br/>`app/application/prep_character_service.py`<br/>`app/application/story_blueprint_service.py` | POST /api/v1/story/draft<br/>POST /api/v1/rooms/{id}/story/finalize<br/>GET /api/v1/catalog | L2, L9 |
| L5 | 对局编排、Agent 与工具 | start/act 主循环、上下文与记忆、LLM 规划/叙事、CoC 守秘人契约与失败前进、工具网关、暗线任务 | `app/application/game_service.py`<br/>`app/application/game_checkpoint_scene_mixin.py`<br/>`app/application/game_item_channel_mixin.py`<br/>`app/application/game_ai_proposal_mixin.py`<br/>`app/application/game_narration_mixin.py`<br/>`app/application/kp_ooc_service.py` | POST /api/v1/rooms/{id}/start<br/>POST /api/v1/rooms/{id}/actions<br/>工具网关 / agent_job worker | L3, L4, L9 |
| L6 | 节点路由与结局 | 关键节点、条件/关键词/四态分支、线索与 flags、结局选择与语义可达性 | `app/domain/story_graph.py`<br/>`app/domain/story_triggers.py`<br/>`app/application/reachability_service.py` | 工具 resolve_node<br/>GET /rooms/{id}/snapshots 中的图检查 | L5 |
| L7 | 意图、引导与重规划 | 规则意图分类、五级引导、卡关耗尽信号、条件阻塞后的恢复路径节点化（recovery node，带确定代价） | `app/application/intent_classifier.py`<br/>`app/application/intent_classifier_llm.py`<br/>`app/application/intent_cluster_service.py`<br/>`app/application/intent_registry.py`<br/>`app/domain/intent_labels.py`<br/>`app/application/guide_policy.py` | TurnSnapshot.intent_label / guide_* / replan_mode<br/>事件 hint.offered / guide.exhausted / replan.applied / recovery.node.created / story.branch.entered / story.branch.exited | L5, L6 |
| L8 | 观测、诊断与评测 | 事件回放、交互埋点、反馈、回合快照、只读诊断、E2E 与风格量化 | `app/application/analytics_service.py`<br/>`app/application/feedback_experience_service.py`<br/>`app/application/dataset_export_service.py`<br/>`app/application/rag_usage_service.py`<br/>`app/application/rag_log_service.py`<br/>`app/domain/rag_log.py` | GET /api/v1/rooms/{id}/analytics<br/>GET /api/v1/rooms/{id}/snapshots<br/>GET /api/v1/rooms/{id}/diagnosis<br/>GET /api/v1/rooms/{id}/agent-trace<br/>POST /api/v1/quality-platform/evaluations<br/>POST /api/v1/quality-platform/evaluations/{id}/rewrite<br/>GET /api/v1/quality-platform/summary<br/>GET /api/v1/quality-platform/llm-usage<br/>GET /api/v1/quality-platform/agent-jobs<br/>POST /api/v1/quality-platform/agent-jobs/{job_id}/cancel<br/>GET /api/v1/quality-platform/rag-logs<br/>GET /api/v1/quality-platform/rag-logs/{log_id}<br/>POST /api/v1/quality-platform/rag-logs/{log_id}/replay<br/>POST /api/v1/quality-platform/branch-evaluations<br/>POST /api/v1/quality-platform/story-chain-evaluations<br/>GET /api/v1/quality-platform/story-chain-evaluations<br/>GET /api/v1/quality-platform/non-narrative-evaluations<br/>POST /api/v1/quality-platform/e2e/run<br/>POST /api/v1/quality-platform/tuning/analyze<br/>POST /api/v1/quality-platform/tuning/apply<br/>POST /api/v1/quality-platform/experiments/ab-compare<br/>GET /api/v1/quality-platform/experiments/assignment<br/>POST /api/v1/quality-platform/experiences/auto-promote<br/>POST /api/v1/quality-platform/story-chain-evaluations/rooms/{id}<br/>GET /api/v1/quality-platform/other-evaluations<br/>GET /api/v1/quality-platform/experiences/active-context<br/>POST /api/v1/quality-platform/experiences<br/>POST /api/v1/quality-platform/regressions<br/>POST /api/v1/quality-platform/experiences/rollout<br/>POST /api/v1/quality-platform/regression-suites<br/>GET /api/v1/quality-platform/regression-suites<br/>POST /api/v1/quality-platform/regression-runs<br/>GET /api/v1/quality-platform/regression-runs<br/>GET /api/v1/quality-platform/regression-runs/{id}<br/>POST /api/v1/quality-platform/regression-runs/{id}/execute<br/>GET /api/v1/quality-platform/calibration/export<br/>POST /api/v1/quality-platform/jobs<br/>GET /api/v1/quality-platform/jobs/{id}<br/>GET /api/v1/quality-platform/trends<br/>GET /api/v1/quality-platform/evaluations/{id}/diff<br/>PATCH /api/v1/quality-platform/experiences/{id}<br/>GET /api/v1/quality-platform/subplatforms<br/>GET /api/v1/quality-platform/experiences<br/>POST /api/v1/quality-platform/llmops/datasets<br/>POST /api/v1/quality-platform/llmops/baselines<br/>POST /api/v1/quality-platform/llmops/rubric-calibrations<br/>POST /api/v1/quality-platform/llmops/canaries<br/>POST /api/v1/quality-platform/llmops/eval-jobs<br/>POST /api/v1/quality-platform/llmops/threshold-reviews<br/>GET /api/v1/quality-platform/first-token | L5, L6, L7, L9 |
| L9 | 持久化、迁移与运行时 | SQLAlchemy 模型/仓储/事务、Alembic 迁移、配置与本地一键启动 | `app/config.py`<br/>`app/infrastructure/db/*.py`<br/>`app/infrastructure/db/repositories/*.py`<br/>`app/infrastructure/__init__.py` | db_session()<br/>alembic upgrade head<br/>scripts/dev_up.py | - |
| L10 | 客户端呈现与交互 | 大厅/房间/角色/地图/骰子/笔记本的前端界面与客户侧计时 | `app/static`<br/>`app/static/images` | 浏览器 http://127.0.0.1:8900<br/>WS 房间事件流 | L1 |
| L11 | 质量、治理与可检测性 | 层注册表、模块覆盖、简图同步、量化状态页、pytest 与 E2E 验收 | `app/application/platform_layers.py` | python scripts/layers.py check<br/>python scripts/layers.py find <关键词><br/>python scripts/layers.py status --write<br/>pytest tests/test_layers.py | - |

## 每层可量化信号

### L1 入口、接口与账号

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `accounts` | 账号数 | `db:user.count` | >= 0 |
| `profiles` | 档案数 | `db:profile.count` | >= 0 |
| `mode_services` | 可用模式服务 | `runtime:mode_health` | >= 1 |

### L2 大厅、房间与席位

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `rooms_total` | 房间总数 | `db:room.count` | >= 0 |
| `rooms_playing` | 进行中房间 | `db:room.status:playing` | >= 0 |
| `members_total` | 席位成员 | `db:room_member.count` | >= 0 |

### L3 规则、检定与角色卡

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `checks_total` | 检定次数 | `event:check.resolved` | >= 0 |
| `ruleset_count` | 规则集种类 | `db:room.ruleset_count` | >= 0 |

### L4 故事准备与内容包

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `content_packs` | 内容包 | `static:content_packs` | >= 3 |
| `story_finalized` | 正式故事数 | `event:story.finalized` | >= 0 |

### L5 对局编排、Agent 与工具

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `actions_total` | 玩家行动 | `db:interaction_event.action.count` | >= 0 |
| `llm_fallbacks` | LLM 降级 | `event:llm.fallback` | >= 0 |
| `tool_failures` | 工具失败 | `event:agent.tool_call.failed` | >= 0 |
| `failure_forward_applied` | 失败前进代价 | `event:keeper.failure_forward` | >= 0 |
| `failure_cost_ratio` | 失败带代价比例 | `snapshot:failure_cost_ratio` | >= 0.8 |
| `npc_talks` | NPC 交涉 | `event:npc.talk` | >= 0 |

### L6 节点路由与结局

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `nodes_resolved` | 节点结算 | `event:node.resolved` | >= 0 |
| `endings_reached` | 结局到达 | `event:ending.reached` | >= 0 |
| `blocked_ending_ratio` | 结局阻塞比例 | `snapshot:blocked_ending_ratio` | <= 0.5 |

### L7 意图、引导与重规划

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `hints_offered` | 提示发放 | `event:hint.offered` | >= 0 |
| `guide_exhausted` | 引导耗尽 | `event:guide.exhausted` | >= 0 |
| `replans_applied` | 重规划执行 | `event:replan.applied` | >= 0 |
| `recovery_nodes_created` | 恢复节点物化 | `event:recovery.node.created` | >= 0 |
| `intent_other_ratio` | 未分类意图比例 | `snapshot:intent_other_ratio` | <= 0.4 |

### L8 观测、诊断与评测

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `snapshots` | 回合快照 | `db:turn_snapshot.count` | >= 0 |
| `interactions` | 交互埋点 | `db:interaction_event.count` | >= 0 |
| `feedback` | 反馈评分 | `db:feedback.count` | >= 0 |
| `golden_sources` | 真实 CoC 黄金来源 | `static:golden_sources` | >= 3 |
| `prompt_budget_samples` | Prompt 分段预算样本 | `snapshot:prompt_sections_samples` | >= 0 |

### L9 持久化、迁移与运行时

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `tables` | 数据表 | `static:tables` | >= 10 |
| `migrations` | 迁移版本 | `static:migrations` | >= 1 |
| `db_size_mb` | 数据库体积 | `static:db_size_mb` | >= 0 |

### L10 客户端呈现与交互

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `static_files` | 前端资源 | `static:static_files` | >= 1 |
| `client_events` | 客户端决策耗时上报 | `db:interaction_event.client_ms.count` | >= 0 |

### L11 质量、治理与可检测性

| 信号 | 名称 | 来源 | 目标 |
| --- | --- | --- | --- |
| `app_modules` | 应用模块 | `static:app_modules` | >= 1 |
| `mapped_module_ratio` | 模块归属率 | `static:mapped_ratio` | >= 0.999 |
| `layers_with_signals` | 有信号的层 | `static:layers_with_signals` | >= 1 |
| `tests_total` | 测试文件 | `static:test_files` | >= 1 |
| `tests_passed` | 最近测试通过数 | `pytest:passed` | >= 1 |

## 已知缺口（自检）

| 层 | 缺口 |
| --- | --- |
| L5 | GameService 仍同时承担编排、引导触发、结算与快照写入，后续可按 L5/L6/L7 边界继续拆分。 |
| L5 | CoC 失败代价目前以时间与压力为主，尚未按失败类型分化。 |
| L6 | 结局阻塞比例只统计带 semantic_* 字段的新快照；旧房间会显示 n/a。 |
| L7 | 意图仍是规则分类，复合行动只取最显著一类；重规划只在提示耗尽后触发。 |
| L7 | recovery 代价固定为时间与 scar；超过单房间节点上限后回退放宽既有边。 |
| L8 | 诊断目前按请求实时计算，不落诊断历史；跨局趋势仍靠 E2E 报告。 |
| L8 | 叙事质量中台 Phase 1–4 已落评测/数据子中台、自动改写复评、故事 gate、趋势/diff/经验治理、持久化任务队列与跨故事回归长跑（含留出门禁）；人工校准页与界面化回归面板在后续阶段。 |
| L9 | MySQL 驱动、连接池、四库拓扑与迁移默认值已完成；行锁/事件序号并发压测仍待做。 |
| L9 | 测试、CI、验收脚本与运行时已统一 MySQL 且禁止 SQLite 回退。 |
| L10 | 前端只有资源存在性与客户端耗时上报，缺自动化 UI 回归。 |

## 现状自检

- 模块归属、层完整性、简图同步由 `python scripts/layers.py check` 校验。
- 最近一次运行结果见 `docs/architecture/LAYERS_STATUS.md`。
- 任一 app 模块未归属、任一层缺信号、简图未重渲染，`pytest` 都会失败。
