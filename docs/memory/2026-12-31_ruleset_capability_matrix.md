# 规则集能力矩阵与规则集分支外提（2026-12-31）

## 目标

为后续 DnD/自定义大改预留稳定扩展边界：共享平台不复制，先把散落在应用/领域/工具层的
`ruleset_id == "coc7e"` / `!= "coc7e"` / `"dnd5e_srd"` 行为分支收口为**规则集能力矩阵 + 模式档案**，
保持现有 CoC/DnD/自定义行为零变更。

## 实现

- 新增 `app/domain/ruleset_profiles.py`（单一真源）：
  - `RuleSetProfile` 数据化描述：`capabilities`、`host_label`、`stat_group`、故事基调/技能表/
    属性表/失败代价/救急道具/检定模板/理智触发开关/内容包许可要求等；
  - `profile_for_ruleset`、`capabilities_for_ruleset`、`supports_capability`（支持规则 id、
    descriptor、规则集实例）与 `story_check_action_for`；
  - 未登记规则集回退默认档案，保持旧有通用/d100 行为。
- 规则集 descriptor 的 `capabilities` 改为从能力矩阵引用（CoC/DnD/custom_d100 单源），
  CoC 增加 `keeper_contract`、`coc_tools`、`coc_check_resolution`、`spend_luck`、`push_check`、
  `coc_hp_conditions`、`sanity_madness`、`npc_trust_gating`、`plan_social_profile` 等能力标记。
- 分支外提：
  - `keeper_policy.py` / `madness_service.py`：CoC 守秘人契约、失败前进、疯狂运行时改按能力判断；
  - `context_service.py`：规划期社交摘要、NPC 信任知识门控按能力判断；
  - `story_generator_service.py`：默认标签、网格地图、救急道具、失败代价、角色条件、技能表、
    Mock 检定模板全部改为档案数据；
  - `story_graph.py` / `story_graph_builder_mixin.py` / `story_stage_llm_service.py`：技能别名/
    默认技能/理智触发/调查通用技能由档案驱动；
  - `tools/registry.py` / `tools/plugins/combat.py`：CoC 检定制、幸运/推骰、HP 重伤链、CoC 战斗/
    精神分析/急救工具改按能力判断；
  - `openai_compat.py` 主持人称呼复用 `mode_labels`（背后来自档案）；
  - `content/loader.py` 内容包许可校验按档案要求；
  - `game_service.py` 属性组、`character_service.py`/`narrative_playtest_service.py` 档案 slot
    映射改用共享配置。
- `platform_layers.py` 注册 `ruleset_profiles.py`（L3）与测试；layers 11 层 / 220 模块 PASS。

## 验证（临时隔离 MySQL，已清理）

- 新增 `tests/test_ruleset_capabilities.py`（3 项）：能力矩阵一致性、档案数据保持旧模式行为、
  检定模板/角色条件/救急道具按档案渲染；
- 定向测试：规则集/模式隔离/内容包/DnD/自定义黄金/守秘人/疯狂/故事服务 **58 passed**；
- 全量 MySQL 随机顺序 + 覆盖率：**1245 passed / 86.88%**（门禁 85%）。

## 后续

DnD/自定义大改可按规则集插件 + 能力矩阵继续扩展（规则 hook、内容包数据、专属面板/基线），
不需要在共享流程中新增 `ruleset_id == ...` 分支。
