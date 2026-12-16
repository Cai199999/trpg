# CoC 守秘人契约与失败前进（2026-12-05）

> 2026-12-16 更新：普通失败前进已改为按失败等级与场景压力分级（默认低压力 2 / 常规 3 / 高压力 5 分钟，大失败 ×2，并支持节点覆写），不再统一 `+10`；详见 `2026-12-15_preset_to_generative_evolution_experience.md` 阶段一。

## 目标

把真实 CoC 跑团里最重要的 Agent 行为固化成可注入、可结算、可检测的机制：

1. 失败检定必须继续推进，但不能“零成本白给”；
2. NPC 有目的与立场，不是一次性知识问答机；
3. 线索来自环境/物品/访谈，不只来自检定成功；
4. 场景以新发现或危险收束，不列下一步选项；
5. 每一局都能量化“失败回合是否真的付出了代价”。

## 守秘人契约

模块：`app/application/keeper_policy.py`。

`keeper_contract(ruleset_id)` 仅对 `coc7e` 返回契约，包含 6 条原则：

- 失败前进：失败不阻断剧情，但必须有可见代价；
- NPC 不是问答机：按 goal / attitude / secret 分层给信息；
- 线索三源：环境、物品、访谈；不发明 run_sheet 外事实；
- 理智压力：写感官与代价，不报 SAN/HP 数字；
- 场景收束：用新发现/危险/NPC 反应收尾；
- 调查自主：不替玩家选路线。

`ContextService.build` 把契约放进 `context["keeper"]`；
`openai_compat.build_system_prompt` 渲染成系统提示段落。
非 CoC 模式返回 `None`，提示不变。

## 失败前进结算

`apply_failure_forward(state, ruleset_id, node_id, outcome, clock_min)`：

- 只对 `coc7e` 生效；
- 节点**没有** `failure_effects` 时触发；
- `clock_min += COC_FAILURE_CLOCK_MIN`（默认 10 分钟）；
- `failure_pressure += 1`；
- 返回 `failure_consequence`：时间前后、压力、叙事提示。

已配置 `failure_effects` 的节点仍走原有 HP/SAN/时钟扣除，不重复扣费；
非 CoC 规则集返回 `None`。

## 叙事对齐

- `resolve_node` 结果新增 `failure_consequence`；
- 叙事阶段构建上下文时，把该结果放进 `keeper_consequence`；
- 系统提示的叙事指令明确要求：必须把系统已结算的失败代价写进叙事，
  不得忽略，也不得把失败写成成功。
- 自动兜底结算发生在叙事之后，因此该回合的旁白可能不会复述代价；
  代价仍会落状态与事件，下一回合可通过状态/环境继续体现。

## 观测与信号

- 事件：`keeper.failure_forward`；同时写 `state.changed(clock_min,
  reason=keeper_failure_forward)`。
- 快照 schema v4：新增 `keeper.contract` 与
  `keeper.failure_consequence`。
- 诊断：`metrics.coc_keeper`（失败回合、有代价回合、比例）；
  比例 < 0.8 时输出 `coc.failure_without_cost`（warning）。
- 层信号（L5）：
  - `failure_forward_applied`：事件计数；
  - `failure_cost_ratio`：CoC 失败回合中结算代价的比例，目标 ≥ 0.8。

## NPC 信任分层（同日续做）

新增 CoC 工具 `npc_talk`（仅 CoC 规则暴露）：

- 参数：`npc_id`、`approach`（persuade / intimidate / bargain / comfort）、
  可选 `difficulty`；
- 内部执行一次社交检定：success `trust +1`、critical_success `+2`、
  critical_failure `-1`，范围 0–3；
- `knowledge_for_trust` 按层返回 NPC 愿意透露的信息：
  0 层只表现态度，1 层第 1 条，2 层前 2 条，3 层全部；
  也支持内容包显式 `knowledge_tiers`；
- **secret 原文永不下发**：上下文只给 `has_secret` 标记；
- `npc_trust` 写入房间状态，跨回合与玩家共享；对 LLM 隐藏原始 map，
  只通过 `world.npcs[].trust / trust_label / knowledge` 呈现；
- 非 CoC 模式保持原有完整 knowledge/secret 结构，不改变行为。

事件 `npc.talk`（dm）记录 NPC、approach、四态、trust 前后与新信息；
诊断输出 `coc_npc`（talks / refusals / refusal_ratio / avg_trust），
交涉 ≥3 次且拒绝率 ≥80% 时提示 `coc.npc_dialogue_stuck`。

## 测试

`tests/test_keeper_policy.py` + `tests/test_npc_trust.py` 覆盖：

- 契约只对 CoC 生效；
- 失败前进只改 CoC 状态，时间与压力正确；
- 契约与 `keeper_consequence` 渲染进系统提示；
- 真实房间：失败结算 → 状态、事件、快照三处都有代价；
- knowledge 分层、secret 边界、CoC/非 CoC 上下文隔离；
- 真实 `npc_talk`：两次成功交涉 0→1→2，只返回对应层信息；
- 诊断在只有一半失败回合有代价时报 `coc.failure_without_cost`。

全量：**240 passed**；层自检：11 层 / 77 模块 / 37 项信号。

## 边界与下一步

- 当前失败代价统一为时间 + 压力，尚未按失败类型分化为资源/线索/NPC 态度。
- NPC trust 目前只由 `npc_talk` 的社交检定推进，尚无跨场景长期关系。
- 下一步可做 CoC 风格评测：检定频率、GM/玩家占比、钩子率与
  真实跑团黄金数据集对照；以及线索质量诊断。
