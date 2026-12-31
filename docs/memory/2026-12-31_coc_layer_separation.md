# CoC 三层归属审计与底座剥离（2026-12-31）

## 产出

- 架构审计文档：`docs/architecture/COC_LAYER_AUDIT.md`
  - 逐模块归属：通用内核 / 规则适配层（SPI+实现）/ CoC 专属
  - 泄漏清单与 Phase 2 迁移表（角色 Agent CoC 规则、story_graph `san_triggers`、
    narration_validator 资源正则、world 生命周期/失败效果、评测默认 coc7e 等）
  - SPI 四核心扩展点（check / effect / actor schema / turn-encounter flow）与决策门
- 代码剥离（零行为变更）：
  - `app/tools/registry.py` 移除全部 CoC 方法/CoC import/CoC 术语，改为调用
    `app/domain/rulesets/spi.py` 可选钩子；`_run_check` 只做 SPI 分发。
  - 新增 `app/domain/rulesets/spi.py`：`normalize_check_args`、`normalize_check_request`、
    `resolve_check_request`、`is_auxiliary_check`、`annotate_hidden_check`、
    `resolve_planned_check`、`score_custom_check_candidate`、`active_sheet_for`。
  - CoC 规则集实现 `prepare_check_args` / `resolve_check_semantics` /
    `is_auxiliary_check` / `annotate_hidden_check` / `resolve_planned_check`；
    DnD/自定义各自实现 `resolve_planned_check`。
  - `host_plan_service.py` 计划期检定去重改为规则集 SPI 钩子，移除 coc_intents/coc_skills 依赖。
  - CoC 工具处理器迁入规则集包：
    - `app/rulesets/coc7e/combat_tools.py`（原 `tools/plugins/combat.py`）
    - `app/rulesets/coc7e/npc_tools.py`（原 `tools/plugins/npc.py`）
    - `app/rulesets/coc7e/tool_hooks.py`（暗骰/幸运/推骰/SAN 后果/NPC 信任/重伤链/大失败惩罚/失败前进）
  - 新增 `app/rulesets/rule_plugins.py` 组合根；`ToolRegistry.__init__` 动态绑定规则插件；
    通用 `tools/plugins/` 仅保留 items/branching/world；清理 items/branching 失效 CoC import。
  - 通用插件 `world.py` 增加 `plugin_id` 元数据并纳入插件摘要。
- 测试：
  - `tests/test_ruleset_capabilities.py` 增内核无 CoC 术语断言 + SPI 钩子行为 + 组合根归属断言；
  - `tests/test_tool_policy_plugins.py` 更新插件清单（generic + coc_combat/coc_npc/coc_hooks）；
  - 定向测试通过；全量 MySQL 随机顺序 + 覆盖率 **1246 passed / 86.88%**；
    layers 检查 11 层 / 223 模块 PASS。

## 后续

- Phase 2：角色 Agent 的 CoC 规则适配（CharacterRulesAdapter SPI）、world/lifecycle 与失败
  效果资源字段声明化、story_graph `san_triggers` 通用化（含兼容别名）、资源校验正则外提；
- 然后执行 DnD 垂直切片与自定义声明式最小版，按 `COC_LAYER_AUDIT.md` 决策门验收。


## 追加：world/lifecycle 与失败资源字段声明化（2026-12-31）

- `tools/plugins/world.py` 移除 `_handle_lifecycle`（`coc_lifecycle` 专属），迁入
  `app/rulesets/coc7e/tool_hooks.py`（handler_keys 增加 `lifecycle`）。
- 失败代价资源结算改走 SPI：`app/domain/rulesets/spi.py::apply_failure_resource_effects`；
  CoC 实现 `hp/sanity -> derived.hp/derived.san`，DnD 实现 `hp/temp_hp -> derived`，
  Custom 实现 `hp/sanity` 顶层字段；generic world 插件只处理 `clock_min` 与统一事件记账。
- 通用插件 `world.py` 源码移除 `sanity/permanent_madness` 等 CoC 字面量；
  `tests/test_ruleset_capabilities.py` 增加源码泄漏断言 + 三规则集失败资源结果断言。
- 回归：定向 **104 passed**；全量 MySQL 随机顺序 + 覆盖率 **1247 passed / 86.88%**。
- 剩余 Phase 2：角色 Agent `CharacterRulesAdapter`、`story_graph.san_triggers` 通用化、
  `narration_validator`/`kp_assist_quality_service` 资源正则外提、故事生成调查模板数据化、
  评测默认 `coc7e` 收敛与 DnD/自定义专属基线。


## 追加：角色创建规则适配器 CharacterRulesAdapter（2026-12-31）

- 新增 `app/rulesets/coc7e/character_rules.py::CocCharacterRulesAdapter`：
  技能预算/职业点分配（`suggest_skills`、`_skill_focus`、`_skill_priority`、`_add_skill_points`）、
   技能提示（`skill_prompt`）、技能点文案（`skill_points_text`）、自定义技能解析
   （`apply_custom_skill_request`）、技能警告（`skill_warnings`）、已加点技能（`raised_skills`）。
- 新增 `app/rulesets/character_adapters.py` 组合根 + SPI `character_rules_for_slot`；
  通用 `character_agent_rules_mixin.py` / `character_agent_service.py` 不再 import
  `coc_skills` / `COC_SKILL_*`；默认姓名池迁到通用 `app/domain/character_names.py`。
- 测试：`tests/test_coc_skills.py` 改为直接验证适配器；`tests/test_ruleset_capabilities.py`
  增加适配器归属与内核无 coc import 断言；定向 82 passed；
  全量 MySQL 随机顺序 + 覆盖率 **1248 passed / 86.92%**。
- 仍余债务：角色 Agent 的 slot 文案/开场问题/背景摘要分支与职业推断词表尚未适配器化。


## 追加：叙事状态校验资源声明化（2026-12-31）

- 新增 `app/domain/rulesets/narration_spec.py`：`NarrationValidationSpec` 声明资源字段别名/路径
  （hp/mp/san/幸运、DnD hp/temp_hp、Custom hp/sanity）与硬矛盾（永久疯狂等），三规则集实现
  `narration_validation_spec`；通用默认仅 hp/死亡。
- `app/application/narration_validator.py` 移除硬编码 `hp|mp|san|幸运|理智|生命` 正则、
  `_sheet_number` 分支与 `_INSANE_RE`，改为按 `ruleset` 声明动态构建；`GameService` /
  `GameNarrationMixin` 调用传入 `ruleset`；内核源码无 CoC 术语（测试断言）。
- 新增测试：`tests/test_ruleset_capabilities.py` 增加三规则集资源断言（DnD 不报永久疯狂、
  Custom 理智、CoC SAN+疯狂）；定向 19 passed；全量 MySQL 随机顺序 + 覆盖率
  **1252 passed / 86.80%**。
- 剩余 Phase 2：角色 Agent 展示分支适配器化、`story_graph.san_triggers` 通用化、
  `kp_assist_quality_service`、评测默认 coc7e。


## 追加：评测默认规则集配置化（2026-12-31）

- `app/config.py` 新增 `DEFAULT_EVAL_MODE`（默认 `coc`）；`mode_config.default_eval_ruleset_id()`
  按配置返回默认规则 id。
- `narrative_playtest_service` 与 `narrative_regression_service` 未显式给 `ruleset_id` 时
  改用该 helper，不再写死 `coc7e`；`narrative_playtest_service` 的 profile slot 映射复用
  `MODE_BY_RULESET`；`eval_service.SCENARIOS` 的 CoC 条目属于显式场景夹具保留。
- 测试：`tests/test_ruleset_capabilities.py` 增加默认模式切换断言；
  定向 50 passed；全量 MySQL 随机顺序 + 覆盖率 **1253 passed / 86.81%**。
- 剩余 Phase 2：角色 Agent 展示分支适配器化、`story_graph.san_triggers` 通用化、
  `kp_assist_quality_service` 资源正则（KP 评测域）。


## 追加：角色 Agent 展示分支适配器化（2026-12-31）

- 新增 `app/rulesets/character_rules_base.py`（`CharacterCreationAdapter` 基类：
  展示文案/基础字段填充/背景结构/默认姓名职业/暗线/头像徽记/技能默认空实现）；
- 新增 `app/rulesets/dnd5e/character_rules.py`、`app/rulesets/custom_d100/character_rules.py`；
  `CocCharacterRulesAdapter` 继承基类并承接 CoC 专属展示/职业/背景/模板实例/暗线/徽记逻辑；
  `character_adapters.py` 为 coc/dnd/custom 全量登记（未知 slot 回退 custom）。
- `character_agent_service.py` / `character_agent_rules_mixin.py` 全部 `slot == "coc"/"dnd"`、
  `"coc":/"dnd":` 分支与展示文案移到适配器；`_fill_basic_fields`/`_describe_basic`/
  `_first_question`/`_second_question`/`_apply_background`/`_summary`/`_suggest_secret`/
  mock 推荐与 AI 创建/头像/默认名均通过 `character_rules_for_slot`；
  内核源码已无模式分支（测试断言）。
- 定向角色相关测试 95 passed；全量 MySQL 随机顺序 + 覆盖率 **1254 passed / 86.84%**；
  layers 11 层 / 232 模块 PASS。
- 剩余 Phase 2：`story_graph.san_triggers` 通用化（含兼容别名）、`kp_assist_quality_service`
  资源正则（KP 评测域）。


## 追加：KP 辅助质量状态资源声明化（2026-12-31）

- `kp_assist_quality_service.py` 移除硬编码 `hp|san|理智|生命值` 状态变更正则与
  `_DEFAULT_ALLOWED_STATE_PATHS`（hp/sanity/san 列表）；改为按 `ruleset` 的
  `narration_validation_spec` 动态生成：
  - `check_gm_assist_output(..., ruleset=None)` 动态匹配状态变更声明；
  - `validate_state_patch` / `check_state_writeback` 默认允许路径 = 通用状态键 +
    规则集资源 key/aliases；
  - 保留 `ruleset=None` 通用默认（仅 hp 与通用状态键）。
- `tests/test_ruleset_capabilities.py` 增加 CoC/DnD 差异断言（CoC 识别 SAN 状态变更与
  `/san` patch，DnD 不将其识别为资源但仍识别 HP）。
- 定向 24 passed；全量 MySQL 随机顺序 + 覆盖率 **1255 passed / 86.85%**。
- 剩余 Phase 2 仅 `story_graph.san_triggers` 通用化（含兼容旧字段别名）。


## 追加：故事异常/压力触发字段通用化（2026-12-31）

- 新增 `app/domain/story_triggers.py`：
  - 规范字段 `hazard_triggers`，兼容旧字段 `san_triggers`（`get_story_triggers`/`set_story_triggers`/
    `has_story_triggers` 读写等价；写入双写）。
- `story_graph`：`normalize_generated_san_triggers` 通用化为
  `normalize_generated_hazard_triggers`（保留旧函数名别名）；normalize/repair/merge 改走 helper，
  输出同时含 `hazard_triggers` 与 `san_triggers` 兼容别名。
- 同步接入：`story_stage_llm_service`（allowed fields 兼容双字段）、`story_consistency_service`、
  `story_generator_service`、`story_graph_builder_mixin`、`context_service`、`story_package`、
  `story_blueprint`、`story_generation_gate`（读取使用 helper，repair 写回）、
  `narrative_quality_platform`（`format_hazard_trigger_lines`，保留旧函数名别名）。
- 兼容约束：LLM 阶段提示词/质量报告 issue 字段路径仍使用旧字段名以兼容既有黄金数据/前端；
  所有领域读写通过 helper，新规则/新代码使用 `hazard_triggers`。
- 测试：`tests/test_ruleset_capabilities.py` 增加 canonical + legacy 双字段读写测试；
  定向 95 passed；全量 MySQL 随机顺序 + 覆盖率 **1256 passed / 86.86%**。
- Phase 2 审计清单已全部完成或明确为兼容保留项。
