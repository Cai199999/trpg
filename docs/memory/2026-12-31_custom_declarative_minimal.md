# Step 3：自定义平台声明式最小版（2026-12-31）

## 目标

只用 JSON 配置表达“属性 + 骰子表达式 + 检定公式 + 状态效果”，跑通最小检定与状态变更 E2E；
不在共享内核增加自定义规则专属逻辑，也不做可视化规则编辑器。

## 实现

- 安全公式求值器 `app/domain/rulesets/declarative.py`
  - 白名单 AST：常量、变量、算术、比较、布尔、条件表达式、`min/max/abs/round/int/float/clamp`；
  - 禁止属性访问/下标/推导式/lambda/赋值，非有限数值拒绝。
- 声明式规则引擎 `app/rulesets/custom_d100/declarative.py`（`DeclarativeRuleSet`，`custom_d100@3.0`）
  - 配置 `app/content/declarative/custom_d100_v3.json`：
    - `attributes`：属性 id/label/default → 角色 schema/初稿/面板；
    - `check`：`dice` 骰子表达式、`target_formula`、`success_formula`、
      `critical_formula`/`fumble_formula`、难度档位与详情模板；
    - `resources`：资源 id/label/max_field/initial/minimum；
    - `effects`：字段别名、`delta_formula`/`set_formula`、按资源覆写公式；
    - `prompt_fragment` 与最小工具目录（roll_dice/check_skill/move_token/update_character/resolve_node）。
  - `descriptor`：`custom_d100@3.0`，`engine_key=custom_d100_declarative`，
    capabilities 增加 `declarative`。
- 接入：`app/rulesets/factory.py` 注册 `custom_d100@3.0`；迁移
  `0047_custom_declarative_ruleset` 写入规则目录（不改变 2.0 默认版本）；内容包
  `custom_lighthouse` 支持 3.0（schema 映射 2.0）。

## 验证

- 新增 `tests/test_custom_declarative.py` 2 项：
  1. 使用替代配置（`1d20` + `roll >= 10 + bonus` + `current + delta * 2`）
     验证检定/效果/面板/工具枚举全部随配置变化（证明非硬编码）；
  2. 通过 `RoomService` 创建 `custom_d100@3.0` 房间 + `GameService.start`，
     执行 `check_skill` 与 `update_character`，验证 `check.resolved` 携带
     `ruleset_version=3.0`、HP 持久化与 `state.changed` 事件。
- 定向 30 passed；全量 MySQL 随机顺序 + 覆盖率 **1251 passed / 86.78%**；
  layers 11 层 / 228 模块 PASS。

## 结论

自定义平台规则可以通过 JSON 声明表达最小检定/公式/状态效果，无需改共享内核；
SPI 边界通过三项验证（CoC 剥离 → DnD 垂直切片 → 自定义声明式最小版）。

## 下一步

收尾剩余 Phase 2 债务（角色 Agent 展示分支适配器化、`story_graph.san_triggers` 通用化、
`narration_validator` 资源正则、评测默认 coc7e），再按计划回到 CoC 剧情/调查/长团评测深化。
