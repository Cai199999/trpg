# 模式 Feature：自定义（custom_d100）

- 版本：
  - v1.0：`app/rulesets/custom_d100/v1.py`（历史 d100 兼容）
  - v2.0：`app/rulesets/custom_d100/v2.py`（难度档位由内容包 `mechanics` 驱动，默认版本）
  - v3.0：`app/rulesets/custom_d100/declarative.py`（JSON 声明式最小版）
- 声明式配置：`app/content/declarative/custom_d100_v3.json`
  - `attributes`、`resources`、`check`（dice/target_formula/success_formula/
    critical_formula/fumble_formula/难度档位）、`effects`（aliases/delta_formula/
    set_formula/per_resource）、`prompt_fragment`
  - 安全公式求值：`app/domain/rulesets/declarative.py`（白名单 AST）
- 角色创建适配器：`app/rulesets/custom_d100/character_rules.py` +
  `CustomFormAdapter`
- 内容包：`app/content/packs/custom_lighthouse/`（支持 1.0/2.0/3.0）
- 架构接入：工厂注册 `custom_d100@3.0`；迁移 `0047_custom_declarative_ruleset`
- E2E：`tests/test_custom_declarative.py`（替代配置证明数据驱动；房间 check/effect E2E）
- 当前边界：仅声明式最小版，不含可视化规则编辑器/复杂回合流程
