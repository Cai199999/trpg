# 能力矩阵与模式档案

真源：`app/domain/ruleset_profiles.py`（`RuleSetProfile` / `RULE_SET_PROFILES`）。
规则集 descriptor 的 `capabilities` 从该矩阵引用，应用层通过 `supports_capability` 判断。

| 能力 | CoC（coc7e） | DnD（dnd5e_srd） | Custom（custom_d100） |
|---|---|---|---|
| 核心骰子/检定 | d100 掷低（技能百分比/属性） | d20 掷高（技能/豁免/攻击/法术） | d100 掷低（v1/v2）/配置公式（v3） |
| 属性字段 | `characteristics` | `abilities` | `attributes` |
| 故事基调 | cosmic_horror/dark/investigation | fantasy/epic/combat | mystery/dark/investigation |
| 异常/压力触发 | 生成且 `check_kind=sanity` | 不生成 | 生成且 `check_kind=sanity` |
| 特殊能力 | sanity / luck spend / push / opposed / coc_tools / keeper_contract / npc_trust_gating / plan_social_profile / coc_hp_conditions / sanity_madness | abilities/saves/combat/spells/rest | skills/resources（+ v3 declarative） |
| 内容包许可 | 非官方兼容声明 | CC-BY-4.0 + NOTICE + URL | 自研许可 |
| 默认评测模式 | `DEFAULT_EVAL_MODE`（可配置） | 同左 | 同左 |

能力矩阵同时决定：
- 故事生成档案（基调/技能表/属性表/失败代价/救急道具/检定模板/网格地图/许可要求）；
- 可选 SPI 钩子的默认回退与三模式差异；
- 架构边界检查脚本中的能力覆盖断言。
