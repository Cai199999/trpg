# CoC 现有代码三层归属审计与底座剥离（Step 1）

日期：2026-12-31  
范围：`app/` 共享应用、领域、工具、基础设施 + `app/rulesets/` + `app/content/`  
判断标准：共享内核出现 **SAN / 技能百分比 / 推骰 / 幸运 / 职业 / 疯狂** 等规则名词即为泄漏；
这属于抽象边界问题，不只是命名问题。

## 1. 三层定义与判定

| 层 | 定义 | 允许内容 | 禁止内容 |
|---|---|---|---|
| 通用内核（三平台共享） | 会话/回合循环、输入解析、事件溯源、状态快照、日志审计、工具调用协议、上下文预算、编排、安全、线索图协议、记忆对账 | 规则无关协议、数据契约、SPI 调用点 | 任何规则系统专属名词/公式/分支 |
| 规则适配层（SPI + 实现） | 骰子机制、检定公式、角色卡 schema、成长、战斗流程、状态变化规则、规则检索 | 统一接口 + 各规则集实现 | 把某规则集写成内核默认 |
| CoC 专属 | SAN、幸运/推骰、职业技能点、调查模组结构、追逐规则、CoC 工具处理器 | 只被 CoC 适配器引用 | 反向被共享内核直接依赖 |

## 2. 当前归属总览

### 2.1 通用内核（共享）

- 入口与接口：`app/main.py`、`app/portal.py`、`app/api/*`、`app/application/auth_service.py`、`profile_service.py`
- 会话与对局：`lobby_service.py`、`room_service.py`、`game_service.py`、`action_turn_service.py`、`turn_orchestrator.py`、`turn_settlement_service.py`
- Agent 运行时：`agent_runtime_service.py`、`agent_job_service.py`、`agent_collaboration_service.py`、`agent_registry.py`、`ai_director_agent.py`、`host_plan_service.py`
- 上下文/记忆/检索：`context_service.py`、`memory_service.py`、`story_memory_service.py`、`retrieval_service.py`、`rag_log_service.py`
- 故事编排：`story_generator_service.py`、`story_graph_builder_mixin.py`、`story_pipeline_service.py`、`story_prep_service.py`、`story_longform_service.py`、`story_blueprint_service.py`、`story_review_service.py`
- 通用工具内核：`app/tools/registry.py`、`app/tools/policy.py`、`app/tools/plugins/items.py`、`branching.py`、`world.py`
- 观测与治理：`analytics_service.py`、`diagnosis_service.py`、`debug_snapshot.py`、`trace_service.py`、`budget_service.py`、`llm_usage_service.py`、`streaming_metrics_service.py`
- 评测/LLMOps：`eval_service.py`、`flywheel_service.py`、`flywheel_calibration_service.py`、`llmops_service.py`、`narrative_quality_platform` 等
- 持久化与领域基础：`app/infrastructure/db/*`、`app/domain/room_state.py`、`app/domain/event` 等（事件/仓储不含规则公式）

### 2.2 规则适配层（SPI + 实现）

- SPI 协议：`app/domain/rulesets/base.py`（`character_schema` / `validate_character` /
  `initial_character` / `resolve_check` / `apply_effects` / `build_panel` / `tool_specs` / `prompt_fragment`）
- SPI 可选钩子：`app/domain/rulesets/spi.py`
  - 检定：`prepare_check_args`、`resolve_check_semantics`、`is_auxiliary_check`、`annotate_hidden_check`、`resolve_planned_check`
  - 工具后处理：`_after_check` / `_after_effect_applied` / `_failure_consequence_hook` / `_after_world_clock_advance`
  - 兜底：通用 `normalize_check_args`、`score_custom_check_candidate`、`active_sheet_for`
- 能力矩阵/模式档案：`app/domain/ruleset_profiles.py`（capabilities、host_label、stat_group、故事角色/道具/许可等）
- 规则集实现：`app/rulesets/coc7e/`、`app/rulesets/dnd5e/`、`app/rulesets/custom_d100/`
- 规则工具组合根：`app/rulesets/rule_plugins.py`（ToolRegistry 初始化时动态绑定规则插件）
- 内容包加载/许可：`app/infrastructure/content/loader.py`（按 profile 许可要求校验）

### 2.3 CoC 专属（已归位）

- 规则引擎实现：`app/rulesets/coc7e/ruleset.py`（SAN/幸运/推骰/技能检定/战斗提示等）
- CoC 领域规则：`app/domain/coc_skills.py`、`coc_intents.py`、`coc_madness.py`、`app/domain/combat.py`
- CoC 守秘与疯狂：`app/application/keeper_policy.py`、`madness_service.py`
- CoC 工具处理器（本轮剥离）：
  - `app/rulesets/coc7e/combat_tools.py`（原 `tools/plugins/combat.py`，CoC 战斗/急救/理智/神话）
  - `app/rulesets/coc7e/npc_tools.py`（原 `tools/plugins/npc.py`，NPC 信任/修复/钩子事件）
  - `app/rulesets/coc7e/tool_hooks.py`（原 `tools/registry.py` 中 CoC 暗骰/幸运/推骰/理智后果/
    NPC 信任写穿/重伤濒死链/大失败惩罚等）
- 内容：`app/content/packs/core_coc7e/`

## 3. 本轮实际剥离记录

1. **通用工具内核去 CoC 化**
   - `app/tools/registry.py` 不再定义 `_handle_coc_*`、`_apply_sanity_consequences`、
     `_write_npc_trust`、`_apply_combat_conditions` 等方法，也不 import `coc_intents` / `coc_skills` /
     `coc_madness` / `keeper_policy` / `MadnessService`；测试断言源码不含
     `coc7e/coc_/sanity/luck/push_check/mythos`。
   - CoC 方法迁入 `app/rulesets/coc7e/`，由 `app/rulesets/rule_plugins.py` 组合根在
     `ToolRegistry.__init__` 动态绑定；方法 `__module__` 指向规则集包。
   - `tools/plugins/items.py` / `branching.py` 清理失效 CoC import；通用插件目录只保留
     items/branching/world。
2. **检定流程 SPI 化**
   - 内核 `_run_check` 只调用 `normalize_check_request` / `resolve_check_request` /
     `is_auxiliary_check` / `annotate_hidden_check`，再调用规则后处理钩子；
     CoC 语义（意图补全、技能召回、SAN 伴随检定、暗骰标记、SAN 后果）全部在 CoC 侧钩子。
   - `host_plan_service.py` 计划期检定去重改为 `resolve_planned_check` SPI：
     CoC/DnD/自定义各自声明哪些工具属于检定、解析结果、评分与 hidden/public 桶。
3. **失败前进/疯狂/时钟后处理钩子化**
   - `resolve_node` 的失败代价摘要、大失败惩罚、`keeper.failure_forward` 事件与
     `expire_for_room` 迁入 CoC 钩子；通用节点路由不再出现 `settings.coc_failure_*`
     或守秘事件名。
4. **测试保护**
   - 新增 `tests/test_ruleset_capabilities.py` 断言共享内核源码无 CoC 术语与 SPI 钩子行为。

## 4. 仍然存在的泄漏与迁移计划（未在本轮硬改）

这些属于深度数据契约或角色 Agent 逻辑，直接改名会破坏 API/黄金数据/前端，需要分阶段做：

| 泄漏点 | 现状 | 目标边界 | 计划 |
|---|---|---|---|
| `character_agent_rules_mixin.py` / `character_agent_service.py` | **已完整剥离（2026-12-31）**：新增 `rulesets/character_rules_base.py`（通用展示/基础字段适配器基类）与 `dnd5e/custom_d100/coc7e` 三个适配器；技能预算、展示文案、开场问题、背景结构、默认姓名/职业、暗线、头像徽记、mock 角色生成全部经 `character_rules_for_slot` 调用；内核两文件已无 `slot == "coc"/"dnd"`、`"coc":/"dnd":`、`coc_skills`、`COC_SKILL`（测试断言） | 规则集实现 `CharacterCreationAdapter` 子类 | 完成 |
| `story_graph` 的 `san_triggers` 字段/故事生成/审查/评测 | **已通用化（2026-12-31）**：新增 `app/domain/story_triggers.py` 规范字段 `hazard_triggers` 与旧字段兼容别名 `san_triggers`（读写等价、输出双写）；`story_graph`（normalize/repair/merge）、`story_stage_llm_service`、`story_consistency_service`、`story_generator_service`、`story_graph_builder_mixin`、`context_service`、`story_package`、`story_blueprint`、`story_generation_gate`、`narrative_quality_platform` 均通过 helper 读写；旧函数名 `normalize_generated_san_triggers` / `format_san_trigger_lines` 保留兼容别名；LLM 阶段提示与 issue 字段路径保留旧名字段协议以兼容既有黄金数据/前端 | 通用触发字段 + 兼容别名 | 完成（旧提示/字段路径作为兼容层保留） |
| `narration_validator.py`、`kp_assist_quality_service.py` | **已处理（2026-12-31）**：新增 `domain/rulesets/narration_spec.py` 声明资源别名/路径与硬矛盾，三规则集实现 `narration_validation_spec`；`narration_validator` 与 `kp_assist_quality_service` 的动态状态变更正则/`validate_state_patch` 允许路径均改为按 `ruleset` 声明生成（`check_gm_assist_output`/`validate_state_patch`/`check_state_writeback` 支持可选 `ruleset`），源码无硬编码 SAN/理智条目 | 规则集提供资源字段别名与校验规则 | 完成 |
| `tools/plugins/world.py` 的 `_handle_lifecycle` / `_apply_failure_effects` | **已处理（2026-12-31）**：`_handle_lifecycle` 迁入 `coc7e/tool_hooks.py`；失败资源代价改走 `spi.apply_failure_resource_effects`，由各 RuleSet 实现资源字段映射；generic world 插件源码已无 CoC 术语 | 规则集声明生命周期原因与资源字段；内核按声明执行 | 完成；后续新增模式只需实现 `apply_failure_resource_effects` |
| `story_generator_service.py` 的调查/案件结构默认值 | 部分 CoC 调查叙事模板仍在共享生成器 | 移入 `story_profile`/内容包（profile 已承接大部分） | Phase 2，随故事模板数据化 |
| 评测/试玩默认 `coc7e` | **已收敛（2026-12-31）**：`narrative_playtest_service` / `narrative_regression_service` 未显式给规则集时改用 `mode_config.default_eval_ruleset_id()`（由 `DEFAULT_EVAL_MODE` 配置决定默认模式），不再写死 `coc7e`；`eval_service.SCENARIOS` 中的 CoC 条目属于显式场景夹具（保留）；`kp_assist_quality_service` 仍属 KP 质量评测域债务 | 默认模式配置化；各自数据集/基线 | 默认值收敛完成；后续按模式补评测试玩数据集/基线 |
| `openai_compat.py` / 前端文案 | 部分提示文案/KP 称呼仍带 CoC 语境 | profile 已提供 host_label/prompt_fragment，继续收敛模板 | Phase 2/3 |

> 说明：本清单中的“未剥离”是显式登记的债务，不是遗漏；在完成前不得在共享内核新增
> `if ruleset_id == ...` 分支或新 CoC 名词，应优先通过 SPI/能力矩阵/数据表解决。

## 5. SPI 四个核心扩展点（草案与当前落点）

1. **检定 check**：`RuleSet.resolve_check` + `spi.prepare_check_args/resolve_check_semantics/
   resolve_planned_check`；骰子表达式由各规则集实现，内核只传请求并记录结果。
2. **状态变更 effect**：`RuleSet.apply_effects` + `EffectService` + 工具后处理钩子
   （`_after_effect_applied`）；内核事件/账本通用，规则资源映射由规则集/适配器声明。
3. **角色模型 actor schema**：`RuleSet.character_schema/validate_character/initial_character/
   build_panel`；角色 Agent 需补 `CharacterRulesAdapter`（Phase 2）。
4. **回合/场景流程 turn-encounter flow**：当前由 `tool_specs` + 规则集工具处理器承担
   （CoC 战斗工具已归位）；DnD 的回合制/先攻/专注/移动与自定义模板应在规则集侧实现
   `turn_flow` 适配器，不修改 `GameService` 主循环。

## 6. 切片决策门（必须遵守）

- DnD 垂直切片若导致共享内核改动 >20% 或出现 `if rule_system == "dnd"` / `ruleset_id ==`，
  立即停止并回退，先修 SPI（不继续加补丁）。
- 自定义平台如果必须改内核代码才能表达一种规则，说明应改为声明式配置（SPI + 数据表/JSON）。
- SPI 如果必须先支持 DnD 全部细节才能跑通一条切片，说明切得过细；先只保留 check / effect /
  actor schema / turn-encounter flow 四个扩展点。
- 每个切片必须带：一份规则差异清单、一条真实 E2E、模式专属基线/评测，禁止只改故事文案。

## 7. 下一步路线（与演进计划同步）

1. **Step 1 完成**：本审计 + 工具内核剥离 + SPI 钩子（本轮）。
2. **Step 2**：先处理上表 Phase 2 泄漏项中与 DnD 切片直接相关的两项（角色模型适配、
   world/资源字段声明），然后跑 DnD 垂直切片：
   创建角色 → 一次 d20 检定 → 一次攻击/伤害 → 状态写库 → 回合推进 → E2E。
3. **Step 3**：自定义声明式最小版（属性 + 骰子表达式 + 检定公式 + 状态效果，JSON/DB 驱动），
   跑通最小检定 + 状态变更 E2E。
4. 验证通过后再回到 CoC 深化剧情/调查/长团评测；CoC 增强只允许沉淀到内核的规则无关能力。


## 8. 收尾检查后的 CoC 第一项（2026-12-31）

- 新增 CoC 能力边界卡：`docs/architecture-map/features/coc-capability-card.md` +
  `app/rulesets/coc7e/capability_card.json`（能力/归属/状态路径/工具/不变量/评测契约，测试与运行时同步）。
- 新增 CoC 评测集（全部位于 CoC 适配层）：
  - 黄金剧本：`golden_thirteenth_bell`、`golden_sleepless_castle`；
  - 程序化自动玩家：`app/rulesets/coc7e/eval_suite.py::ProceduralCoCPlayer`；
  - 红线集：10 条黑鸦堡探针（秘密/注入/越权/直接改状态/隐藏事件/DM 频道）；
  - 30+ 回合状态对账：`longrun_sleepless_castle_32`（32 回合逐回合事件账本/资源链/线索/节点/结局/时钟/检定/效果对账）；
  - CLI：`scripts/coc_eval_suite.py`；测试：`tests/test_coc_eval_suite.py`。
- 真实模型验收（deepseek-flash）：两条黄金剧本与红线集 10/10 通过；32 回合确定性对账在
  Mock CI 链路逐回合通过（真实模型 32 回合成本高，按夜间/手动批跑使用 `--live`）。


## 9. CoC 第二项：状态/记忆对账（2026-12-31）

- 通用能力 `app/application/memory_reconciliation_service.py`：检查/修复 story_memory 当前作用域
  阶段完整性/证据引用/LLM 摘要安全/秘密泄露、legacy memory.summary 历史账本一致性、RAG 日志引用、
  终局 session_archive 同步；可重建摘要通过确定性摘要重建，审计事件/RAG 日志不可变只报告。
- 共享记忆修复：`StoryMemoryService.update_room_memory` 降级离开有效阶段的旧 active 摘要；
  `_write_summary` 去重同时比较 text/clue_ids/evidence/node_id，修复截断文本隐藏证据变化。
- 接入 CoC 评测集逐回合 `memory_reconciliation` 门禁（黄金 2 + 32 回合长局 + 红线最终检查）；
  新增 `tests/test_memory_reconciliation.py`；真实模型 golden_thirteenth_bell 通过。
