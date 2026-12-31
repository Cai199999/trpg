# Step 2：DnD 垂直切片验收（2026-12-31）

## 范围

按 `docs/architecture/COC_LAYER_AUDIT.md` 的决策门跑通一条最小线，不做法术/网格/升级：
**创建角色 → d20 检定 → 攻击/伤害 → 状态写库 → 回合推进 → 事件序列**。

## 实现与测试

- 新增用例 `tests/test_golden_dnd.py::test_dnd_vertical_slice_create_check_attack_state_turn`
  - 用 `DnD5eRuleSet.initial_character` + `validate_character` 生成/校验内联角色后建房；
  - `dnd_check`（SPI `resolve_planned_check` 预检）→ `dnd_attack`（命中/伤害）→
    `dnd_damage`（hp 写库 + state.changed）→ `resolve_node`（kn_01→kn_02）；
  - 断言事件序号单调唯一、HP 变更持久化、节点推进写入 resolved_nodes。
- 新增真实模型验收脚本 `scripts/dnd_vertical_slice_acceptance.py`，
  产物 `data/golden/eval/dnd_vertical_slice_acceptance_20261231.json`：
  - 真实 `deepseek-flash` 开局（OpenAI 兼容，非 mock）+ 确定性规则工具链；
  - 断言：角色创建合法、d20 persuasion 检定成功、shortsword 命中并造成伤害、
    HP 24→19 持久化、kn_01→kn_02、事件 12 条且序号单调唯一；`passed=true`。
- 决策门复核：本切片未新增共享内核 `if rule_system == "dnd"` / `ruleset_id ==` 分支；
  内核改动仅为既有的 SPI/能力钩子，DnD 规则全部落在 `app/rulesets/dnd5e/` 与 profile 数据。

## 回归

- 定向：`tests/test_golden_dnd.py`（含新切片用例）通过；
- 全量（本轮生产代码变更后）：**1248 passed / 86.92%**（MySQL 随机顺序 + 覆盖率）；
- layers：11 层 / 226 模块 PASS。

## 下一步

Step 3：自定义平台声明式最小版（属性 + 骰子表达式 + 检定公式 + 状态效果配置化，
JSON/DB 驱动），跑通最小检定 + 状态变更 E2E；不在内核增加自定义专属逻辑。
