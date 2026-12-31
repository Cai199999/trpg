# Ruleset SPI 与三模式实现覆盖

## 1. 核心协议（`app/domain/rulesets/base.py`）

| 扩展点 | 接口 | CoC | DnD | Custom |
|---|---|---|---|---|
| 角色 schema | `character_schema` / `validate_character` / `initial_character` | ✅ | ✅ | ✅（v3 配置驱动） |
| 检定 | `resolve_check` | ✅ d100 技能/属性/SAN | ✅ d20 技能/豁免/攻击/法术 | ✅ v1/v2 d100；v3 公式配置 |
| 状态变更 | `apply_effects` | ✅ hp/mp/san/luck | ✅ hp/temp_hp/法术位/长休 | ✅ hp/sanity；v3 资源+公式 |
| 面板 | `build_panel` | ✅ | ✅ | ✅（v3 由资源/属性配置生成） |
| 工具目录 | `tool_specs` | ✅ coc_*/通用工具 | ✅ dnd_*/通用工具 | ✅ check_skill/update_character/...；v3 配置资源枚举 |
| 提示片段 | `prompt_fragment` | ✅ | ✅ | ✅（v3 配置） |

## 2. 可选 SPI 钩子（`app/domain/rulesets/spi.py`）

| 钩子 | 用途 | CoC | DnD | Custom |
|---|---|---|---|---|
| `prepare_check_args` | 检定参数归一/意图补全 | ✅ coc_intents | 通用回退 | 通用回退 |
| `resolve_check_semantics` | 检定语义/技能召回 | ✅ | 通用回退 | 通用回退 |
| `is_auxiliary_check` | 伴随检定不覆盖主线 | ✅ sanity | 默认 false | 默认 false |
| `annotate_hidden_check` | 暗骰附加字段 | ✅ | 默认无 | 默认无 |
| `resolve_planned_check` | 计划期检定去重评分 | ✅ coc_check/hidden | ✅ dnd_check | ✅ check_skill |
| `narration_validation_spec` | 叙事状态断言资源/硬矛盾 | ✅ | ✅ | ✅ |
| `apply_failure_resource_effects` | 节点失败资源代价 | ✅ hp/sanity | ✅ hp/temp_hp | ✅ hp/sanity |
| `apply_failure_forward_hook` / `_after_check` 等 | 失败前进/检定后处理 | ✅ CoC 工具钩子 | 默认无 | 默认无 |
| `intent_skills` | 检定意图→技能族 | ✅ | 默认空 | 默认空 |
| `plan_character_context` | 规划期社交摘要 | ✅ | 默认空 | 默认空 |
| `recent_check_hint` | 最近可补救检定提示 | ✅ 幸运/推骰 | 默认空 | 默认空 |
| `narration_validation_spec` | 资源字段/硬矛盾声明 | ✅ | ✅ | ✅ |

## 3. 角色创建适配器（`app/rulesets/character_adapters.py`、`character_form_adapters.py`）

| 能力 | 接口 | CoC | DnD | Custom |
|---|---|---|---|---|
| 技能规则/技能点 | `CharacterRulesAdapter.suggest_skills/skill_points_text/...` | ✅ | 空实现 | 空实现 |
| 展示文案/背景/姓名/职业 | `CharacterCreationAdapter.*` | ✅ CoC 适配器 | ✅ DnD 适配器 | ✅ Custom 适配器 |
| 表单 schema/校验/基础卡 | `CharacterFormAdapter.*` | ✅ CoCFormAdapter | ✅ DnDFormAdapter | ✅ CustomFormAdapter |

## 4. 规则工具处理器组合根

- `app/rulesets/rule_plugins.py` 将 `app/rulesets/coc7e/{combat_tools,npc_tools,tool_hooks}.py`
  动态绑定到 `ToolRegistry`；
- 通用 `app/tools/plugins/` 只保留 `items / branching / world`；
- `app/tools/policy.py` 为工具权限元数据数据表（统一 Policy Guard 使用）。
