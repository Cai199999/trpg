# 模式 Feature：DnD（dnd5e_srd）

- 规则引擎：`app/rulesets/dnd5e/ruleset.py`（d20 技能/豁免/攻击/法术/长休/条件/面板）
- 角色创建适配器：`app/rulesets/dnd5e/character_rules.py` +
  `DnDFormAdapter`
- 内容包：`app/content/packs/core_dnd5e_srd/`（灰石誓约等）
- 工具：`dnd_check / dnd_save / dnd_attack / dnd_damage / dnd_cast_spell /
  dnd_condition / dnd_rest` + 通用工具
- SPI 实现：核心 6 项 + `resolve_planned_check` + `narration_validation_spec` +
  `apply_failure_resource_effects`（DnD 默认不生成 SAN 触发，不启用永久疯狂）
- E2E：`tests/test_golden_dnd.py::test_dnd_golden_flow`、
  `tests/test_golden_dnd.py::test_dnd_vertical_slice_create_check_attack_state_turn`、
  `scripts/dnd_vertical_slice_acceptance.py`（真实模型开局，passed=true）
- 当前边界：最小可运行 + 垂直切片通过；未做完整职业特性/全法术表/遭遇网格平衡
