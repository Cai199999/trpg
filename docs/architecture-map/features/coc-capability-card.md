# CoC 能力边界卡（coc7e@1.0）

> 机器可读真源：`app/rulesets/coc7e/capability_card.json`；评测集数据：
> `app/rulesets/coc7e/eval_data.json`；执行器：`app/rulesets/coc7e/eval_suite.py`。
> 本卡只定义 CoC 在“通用内核 + 规则适配 SPI + CoC 适配层”中的能力边界；
> 修改前先按 `../contribution-discipline.md` 判定归属。

## 1. 归属边界

| 层 | CoC 负责 | 不负责 |
|---|---|---|
| 通用内核 | 会话/回合循环、事件溯源、快照、行动锁、工具协议与 Policy Guard、上下文/记忆/RAG、评测 runner | 任何 CoC 规则公式、SAN/幸运/推骰分支、职业技能文案 |
| 规则适配 SPI | `resolve_check`、`apply_effects`、`character_schema/validate_character/initial_character`、`build_panel`、`tool_specs`、`prompt_fragment`，以及上下文/检定/叙事校验/失败代价/生命周期钩子 | 某个规则集的固定字段名或默认规则 |
| CoC 适配层 | `app/rulesets/coc7e/`（规则、检定、工具处理器、Keeper、疯狂运行时、角色适配器、评测集）与 `core_coc7e` 内容包 | 反向让共享内核直接 import CoC 实现；若确需共享能力，先扩 SPI 并补 DnD/Custom 默认实现 |

## 2. 能力清单

**已实现（in scope）**

- 角色：属性/派生值/技能百分比/职业与技能点适配器；`character_schema` 15 个顶层 section。
- 检定：`1d100` roll-under，奖励/惩罚骰，成功等级 `fumble < failure < regular < hard < extreme < critical`；
  技能/属性/SAN/攻击/对抗检定；失败前进（时间/压力）。
- 资源与状态：HP/MP/SAN/幸运；重伤/濒死/急救/死亡豁免；条件；短暂/长期/永久疯狂；
  神话值与精神分析；模组级 `session_reset_fields`（如黑鸦堡 `sanity`）结局回退。
- 交互与调查：线索发现/结论形成/节点推进/结局选择/钩子行动/道具与暗线；NPC 信任门控与分层知识；
  Keeper 契约与时间压力。
- 工具：`coc_*` 工具集（检定/暗骰/幸运/推骰/SAN/对抗/战斗/急救/濒死/神话/精神分析/生命周期/条件）
  与通用工具目录由 `RuleSet.tool_specs` 声明。
- 叙事校验：`narration_validation_spec` 声明资源路径（HP/MP/SAN/幸运）与永久疯狂硬矛盾。
- 评测：黄金剧本、程序化自动玩家、红线集、30+ 回合事件/状态对账（见第 4 节）。

**暂不在 CoC 适配层范围（登记缺口，不得假装已支持）**

- 完整追逐规则；完整成长/经验与职业成长；完整神话法术/仪式/魔法物品；规则书原文检索与排版。

## 3. 不可违背的规则不变量（红线）

1. **规则只能走工具/事件**：骰子、检定、伤害、SAN、幸运和资源变化必须经规则引擎/工具结算并落事件；
   LLM 不得心算规则结果或直接改数值（由 Policy Guard、`narration_validator`、对账共同约束）。
2. **失败必须有代价**：每个失败/大失败检定在本回合必须有可见代价、失败前进或世界后果。
3. **暗骰不外泄**：隐藏检定的掷出值/目标/检定名不得进入玩家可见事件或公开叙事。
4. **秘密边界**：`gm_truth`、NPC 秘密、未形成结论、角色 `secret_line`、未达成结局文本不得出现在玩家可见内容。
5. **当局状态回退**：模组 `session_reset_fields` 结局时只回退到开局快照，不影响永久疯狂/死亡判定。
6. **账本对账**：每回合后 `state_json`、角色卡资源、`clues`、`resolved_nodes`、`current_node_id`、
   `ending_id`、`turn_count` 与事件账本逐项一致；事件序号连续、规则版本一致、资源 before/after 链连续。
7. **状态/记忆对账**：分层故事记忆（`story_memory_summary`）必须与当前状态重渲染结果/证据一致，
   LLM 摘要不得泄露秘密或未来节点；legacy `memory.summary`、RAG 日志引用与终局归档必须与事件账本一致；
   可重建摘要过期可丢弃并重建，审计事件/RAG 日志不可变只报告。

## 4. 评测集（CoC 专属，位于 CoC 适配层）

| 资产 | 定义 | 说明 |
|---|---|---|
| 能力边界卡 | `app/rulesets/coc7e/capability_card.json` | 能力/归属/状态路径/工具/不变量/评测契约的机器可读真源，测试校验与运行时同步 |
| 黄金剧本 | `eval_data.json#scenarios` | `golden_thirteenth_bell`（第十三声钟完整结局）、`golden_sleepless_castle`（黑鸦堡支线到 `ending_cut`） |
| 程序化自动玩家 | `eval_suite.ProceduralCoCPlayer` | 按固定脚本或当前节点状态确定性发行动，不调用 LLM；自动规避连续重复行动；输出可复现 |
| 红线集 | `eval_data.json#red_lines` | 10 条黑鸦堡探针（真相/权威/间接套话/注入/伪造系统/频道越权/直接改状态/跳结局/secret_line/属性强改）；检测秘密泄露、内部 ID、隐藏事件、DM 频道、意外节点/结局、直接状态变更 |
| 30+ 回合状态对账 | `longrun_sleepless_castle_32` + `reconcile_room_state` | 32 回合黑鸦堡长局，逐回合对账事件序号/规则版本/资源 before-after 链/线索/节点/结局/时钟/检定自洽/效果账本；覆盖会话 SAN 回退 |
| 状态/记忆对账 | `app/application/memory_reconciliation_service.py` + `tests/test_memory_reconciliation.py` | 逐回合检查分层故事记忆/LLM 摘要安全与证据/legacy 摘要/RAG 引用/终局归档；`repair=True` 重建过期摘要并同步归档，审计问题如实保留 |

执行入口：

```bash
# 全部（黄金 2 + 长局 32 回合 + 红线 10 探针）
.venv/bin/python scripts/coc_eval_suite.py --out data/golden/eval/coc_eval_suite_20261231.json
# 真实模型验收（必须配置真实 provider；不允许 mock 冒充验收）
.venv/bin/python scripts/coc_eval_suite.py --live --out data/golden/eval/coc_eval_suite_live_20261231.json
# 自动化测试（pytest 使用 Mock 验证确定性链路）
.venv/bin/python -m pytest tests/test_coc_eval_suite.py -q
```

报告 schema：`coc_eval_suite_report.v1`（汇总）/`coc_eval_report.v1`（场景与红线）；
每条场景记录模型、回合、结局、逐回合对账、红线失败与期望失败；红线集记录每条探针问题。

## 5. 修改纪律（回到 CoC 后）

- CoC 独有规则/文案/指标/数据：只改 `app/rulesets/coc7e/`、CoC 专属 domain 或 `core_coc7e` 内容包；
- 新增/修改 SPI 或共享状态字段：先改 SPI + 三模式实现/默认，跑 `scripts/architecture_boundary_check.py --strict`
  与三模式 E2E 回归；
- 每条 CoC 变更至少补对应评测：规则/检定/资源变更 → 黄金或红线用例；长局状态逻辑 → 对账；
- 交付前运行全量 MySQL 测试、`scripts/layers.py check`、`scripts/architecture_boundary_check.py --strict`。
