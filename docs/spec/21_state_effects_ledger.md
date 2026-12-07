# 状态变更与效果裁决（设计草案）

> 版本：v0.1（2026-12-07）  
> 状态：**P0.1 已实现**（EffectProposal/Verdict、`effect.*` 事件、显示契约、裁决链快照）；其余未实现  
> 定位：事件/道具影响玩家属性与特质的统一裁决层；后续演进方向。  
> 相关：`06_event_schema.md`、`12_nodes_difficulty_reconnect.md`、`16_context_memory_retrieval.md`、
> `20_items_backpack_effects.md`、`09_eval_design.md`、
> `22_story_generation_and_guidance.md`（故事生成与引导策略）、
> `24_coc_items_evolution.md`（CoC 先行落地）

## 0. 结论

事件或道具影响玩家属性与特质，必须遵循同一条原则：

**状态归引擎，叙事归模型。**

LLM 不直接“决定”掉多少血、获得什么特质；它只能**提议**变更，
由确定性的状态层校验、裁决、执行并记账。关键节点提供硬性触发器，
次要节点提供软性提议空间，账本保证一切可追溯。

优先级结论（对“是否应在测试与 Agent 飞轮之前完成”）：

- **不整体提前**。完整的效果总线、事件溯源、特质内容、道具内容可以后置。
- **但裁决契约必须前置于测试与飞轮**：至少包括“叙事不得直接改状态”、
  Effect 提议 schema、`effect.*` 事件与裁决记录。
- 原因：当前 AI 叙事默认 `canon=True`，未校验内容会直接成为后续检索的事实来源。
  若先跑飞轮再补契约，飞轮会把“叙事即事实”的漂移固化成基线，之后返工成本更高。

## 1. 核心原则

自然语言擅长叙事，不擅长精确状态管理。让模型从故事文本里“回忆”
HP、特质、道具，丢失与漂移是必然的。因此：

- 叙事可以自由扩写氛围，但不能成为状态的真源；
- 任何属性/特质变更都必须经过确定性状态层；
- 模型只负责“发现应该变什么”并提议，不负责“变多少”和“是否合法”；
- 每次变更都要能回答：谁提议、引擎怎么裁决、写入了哪条事件。

## 2. 五种可落地模式

| 模式 | 约束强度 | 可审计 | 实现成本 | 适用 |
| --- | --- | --- | --- | --- |
| 一、标签/标记解析 | 弱 | 弱 | 最低 | 原型、轻规则、次要节点软后果 |
| 二、函数调用/工具化 | 强 | 强 | 低 | **关键节点硬后果、道具使用（首选）** |
| 三、事件总线 + 效果系统 | 强 | 强 | 中高 | 复杂规则、多来源效果、可扩展玩法 |
| 四、事件溯源/账本 | 强 | 最强 | 高 | 防漂移、可回滚、可回放 |
| 五、数据驱动定义 | 中 | 强 | 中 | 预设事件/道具内容、内容包扩展 |

### 2.1 模式一：标签/标记解析

LLM 在叙事中附带结构化标签，例如 `[SAN_LOSS: 2]`、`[HP_LOSS: 3]`、
`[TRAIT_GAIN: "鲁莽"]`；后端解析标签、执行变更，再把干净正文返回玩家。

- 优点：改造量最小，适合快速验证。
- 缺点：标签混在自然语言里，格式漂移、注入、漏解析都难避免。
- 在本项目的位置：只作为**次要节点软提议**的兜底；不作为关键节点方案。

### 2.2 模式二：函数调用/工具化（推荐主路径）

把“施加状态”定义为工具，LLM 只能调用工具提议变更，不能直接改状态：

```text
modify_state(target="character:42", path="characteristics.str", op="add", value=-2,
             reason="摔下楼梯", idempotency_key="turn:128:str")
```

- 优点：参数可校验、调用可审计、与现有 `ToolRegistry` 天然契合。
- 在本项目的位置：**关键节点硬后果、道具使用、检定效果统一走这条路径**。
  进入“诅咒沼泽”时由引擎触发，或要求 LLM 在叙事阶段调用；
  无论谁触发，最终都由状态层执行。

### 2.3 模式三：事件总线 + 效果系统

动作与效果解耦：使用道具/触发事件只是触发器，产生 Effect，
Effect 提交到总线，由总线应用到状态。

- 效果类型：加值（additive）、乘数（multiplicative）、骰子（dice）、标记（flag）。
- 优点：扩展性与可调试性最好，动作→效果→状态链路清晰。
- 在本项目的位置：**当效果来源超过“节点 + 道具”两类、且需要组合叠加时再引入**。
  当前不先建总线，先用工具 + Effect 数据对象，避免过度设计。

### 2.4 模式四：事件溯源/账本

变更不覆写当前值，而是追加不可变事件，当前状态由账本派生。

```text
ATTRIBUTE_MODIFIED / TRAIT_GAINED / ITEM_ACQUIRED / EFFECT_APPLIED
```

- 优点：防漂移的终极保障；天然支持回滚、重放、世界线。
- 在本项目的位置：**分两步**。
  1. 先做到“每次变更都有事件 + 当前状态可校验”（低成本）；
  2. 再决定是否把状态真源彻底改为账本派生（高成本，等分支/回滚需求出现）。
- 注意：本项目现状是 `state_json` 权威 + 事件旁路，不是事件溯源；
  不能把“有事件表”误当成“状态由账本派生”。

### 2.5 模式五：数据驱动的事件/道具定义

效果以数据描述，而不是硬编码：

```json
{
  "target": "characteristics.str",
  "operation": "add",
  "value": 2,
  "reason": "力量腰带"
}
```

- 优点：预设道具/事件可由内容包扩展，不改引擎代码。
- 在本项目的位置：**关键节点与预设道具的硬效果**用数据定义；
  次要节点由 LLM 提议效果对象，引擎校验后决定是否加入效果池。

## 3. 与关键/次要节点架构的整合

分层处理，避免把两类节点混成一个自由发挥的系统：

| 层 | 变更来源 | 谁决策 | 执行方式 |
| --- | --- | --- | --- |
| 关键节点硬变更 | 节点推进、预设陷阱/奖励 | 规则引擎/状态机 | 节点结算时自动触发，LLM 只“得知结果并描写” |
| 次要节点软变更 | 玩家创造性行动、临时道具 | LLM 提议 | 标签或工具调用 → 引擎校验 → 接受/拒绝/修正 |
| 所有变更记录 | 以上两类 | 引擎 | 写入账本，标注来源与所属节点/世界线 |

要点：

- 关键节点的硬后果**不需要 LLM 参与决策**。LLM 的职责是把已确定的结果讲清楚。
- 次要节点的软提议必须可被拒绝。引擎检查规则、冲突、上限，不指望模型自觉。
- 道具的双重身份：
  - 预设道具：数据驱动，随关键节点发放；
  - 临时道具：LLM 提议创建，引擎生成结构化效果数据后纳入状态系统，
    不能只存在于叙事文本里。

## 4. 必须守住的边界

1. **LLM 绝不能直接修改状态**。只能通过标签、工具调用或效果对象提议。
   最终裁决权在确定性引擎层。
2. **变更必须校验**：属性白名单、数值上限、叠加规则、特质不可重复获得、
   作用域（本局/跨局）与生命周期。
3. **叙事与状态分离**：先有裁决结果，再有叙事；叙事不能反过来改状态。
4. **提议可被拒绝**：拒绝也要落事件，记录拒绝原因。
5. **调试快照记录完整裁决链**：
   `提议来源 → 原始提议 → 裁决结果（接受/拒绝/修正） → 账本事件 ID`。
   这样“为什么我的力量突然变高了”可以逐层追溯。

## 5. 建议契约

### 5.1 EffectProposal

```text
EffectProposal
  proposal_id, turn_id, source_type (llm_tool | engine_node | item_use),
  source_id, node_id?, worldline?,
  target_type (character | room | inventory),
  target_id,
  changes: [
    { path, op (add | set | grant | revoke | clamp),
      value | value_expr (dice), reason }
  ],
  scope (scene | session | adventure | permanent),
  trait_scope? (adventures:N | until_event:<id> | permanent),
  trait? {
    trait_id, name, scope,
    effects: [ { path, op, value | value_expr } ],
    stacking (stack | replace | ignore | max)
  },
  idempotency_key,
  created_at
```

数值来源与生命周期：

- `value_expr` 只能是骰子表达式（如 `1d3`、`1d10`），由 `DiceRng` 执行；
  LLM 只提议表达式，不选具体数值；
- `permanent` 仅硬核模式允许，一次性或永久，不做跨 N 次冒险的中间态；
- `adventure` 指当前冒险（一局 = 一次冒险，`session` 同义），
  冒险结束时按账本回滚；**属性效果不使用 `max_adventures`**；
- 特质只绑定角色（`owner_type = character`），用 `trait_scope`；
  `permanent` 特质允许无解除事件，无解即真实永久；
- 特质可以携带属性效果：获得特质时应用其 `effects`，
  特质移除/到期时按 `trait_id` 整体回滚，属性变化与特质共存亡；
  `permanent` 且携带属性的特质仅硬核允许；
- 状态与时间无关：结束条件由状态属性与事件触发决定，不按真实时间过期；
- 每次变化单独记账，回滚按 `idempotency_key` 与 `scope` 逐条执行。

### 5.2 裁决结果

```text
EffectVerdict
  proposal_id, accepted | rejected | modified,
  normalized_changes, rejection_reason?,
  applied_event_ids[], applied_at
```

### 5.3 事件类型

```text
effect.proposed
effect.applied
effect.rejected
attribute.modified
trait.gained
trait.lost
item.created / item.acquired / item.used / item.consumed
item.discarded / item.create_failed
dice.rolled
ending.guaranteed_entered
adventure.rollback_triggered
```

### 5.4 不变量

- 属性变更必须有 `effect.applied` 或 `state.changed` 事件；
- 同一 `idempotency_key` 不得重复应用；
- 越界值按规则 clamp 或拒绝，不能静默写入；
- 特质不可重复获得；同 `trait_id` 不叠加；
- 不同特质的属性效果按规则集 `stacking` 策略处理，默认加性叠加并 clamp；
- 特质移除/到期时，其携带的全部属性效果按 `trait_id` 整体回滚；
- 效果作用域与生命周期明确，退出房间按约定回滚；
- 账本记录来源节点与世界线，支持回放与回滚。

### 5.5 骰子种子与不可变回执

```text
DiceSettlement
  room_id, turn_id, event_seq,
  expr, rolls[], total,
  seed_source (server), seed, rng_version,
  ruleset_version, template_version,
  receipt_id, payload_hash,
  character_fingerprint, world_fingerprint, complete_log_fingerprint,
  storage (dice_receipt | event), immutable
```

- 种子只来自服务端，不接受客户端或叙事模型种子；
- 回放使用 `rolls` 记录值，不重新掷骰；
- `receipt_id = "sha256:<hex>"`，哈希覆盖规范化 JSON
  `{room_id, turn_id, event_seq, expr, rolls, total, seed, versions}`；
- 源指纹分立三项：`character_fingerprint`、`world_fingerprint`、
  `complete_log_fingerprint`，分别计算，不合并；
  `complete_log` 覆盖完整战役日志，不截窗口；
  结算/结局准备前重新计算，任一不一致则拒绝过时准备；
  增量/Merkle 是可选性能实现；
- `dice_receipt` 只增不改不删；终局档案写入后不可修改；
- 事件记录 `seed/rng_version/ruleset_version/template_version`，保证可复现。

### 5.6 效果显示与结算契约（2026-12-07 已定）

核心规则：**显示形式跟随效果定义，结算后才变成具体数值。**

| 效果定义 | 使用/触发前显示 | 结算后显示 | 状态存储 |
| --- | --- | --- | --- |
| `value_expr: "1d3"` | `1d3`（可附 1–3） | `掷出 2，恢复 2` | 最终值 |
| `value: 5` | `+5` | `+5` | 最终值 |
| `op: set` / `clamp` | `设为 0` / `不超过上限` | 同左 | 最终值 |
| 特质带 `value_expr` | 特质描述里写 `发作时 SAN -1d3` | `本次发作 -2` | 特质 + 最终值 |
| 未鉴定/隐藏 | 模糊描述，不显示表达式 | 按叙事揭示；账本仍记录 | 引擎照常结算 |

时序：

```text
使用/触发请求
  → 引擎校验归属/可见性/次数
  → 执行骰子（服务端 seed）
  → clamp / 应用效果
  → 写入角色状态（只存最终值）
  → 写 effect.applied（含 expr/rolls/before/after/receipt）
  → 叙事
  → UI 显示“掷出 X，实际变化 Y”
```

显示细则：

- 使用前只显示定义形式，不显示未来结果；
- 使用后必须同时显示掷值与**实际生效值**：
  如 `掷出 3，SAN 已满，实际 +0`；
- 固定值效果不伪装成骰子；
- 未鉴定/隐藏道具不显示表达式，鉴定或揭示后再显示；
- 属性表只存最终值，不存 `1d3`；表达式留在道具/特质定义与账本里；
- `effect_expr` 是唯一真源，描述文本不得手写另一个数值，避免显示与结算漂移。

掷骰时机：

- 默认 `roll_on: use | trigger`：使用时/特质触发时掷；
- 可选 `roll_on: create`：创建时定值，结果存入 `ItemInstance`，
  使用前显示具体值；必须显式声明，不能默认；
- 回放使用账本记录的掷值，不重新掷骰。

### 5.7 P0.1 实现（2026-12-07）

已落地的最小闭环：

| 位置 | 内容 |
| --- | --- |
| `app/domain/effects.py` | `EffectChange` / `EffectProposal` / `EffectVerdict`、显示格式 |
| `app/application/effect_service.py` | 裁决、幂等、`effect.proposed/applied/rejected`、`state.changed` |
| `ToolRegistry` | `_handle_effect` 走账本；新增 `_handle_propose_effect`；检定效果统一记账 |
| CoC 规则集 | 新增 `propose_effect` 工具（hp/mp/san/luck，value 或 value_expr） |
| `GameService` | AI 叙事 `canon=False` + `proposed=True`；快照记录 `effect_chain` |
| `DebugSnapshotService` | `effect_chain`：提议 → 裁决 → 事件 |
| `tests/test_effects.py` | 显示格式、提议/裁决/幂等、叙事非 canon、快照链 |

未做（留给后续批次）：特质、道具容器、真实世界线、账本回放、`grant/revoke`。

## 6. 现状对照（2026-12-07 核实）

| 能力 | 现状 | 说明 |
| --- | --- | --- |
| 状态权威在引擎 | ✅ 已有 | `Room.state_json` / `RoomCharacter.state_json` 是权威状态 |
| 工具是唯一变更入口 | ✅ 已有 | `ToolRegistry.execute` 白名单 + JSON schema 校验 |
| 关键节点硬推进 | ✅ 已有 | `resolve_node` + 服务端 `_can_resolve_node` 防跳关 |
| 事件追加 | ✅ 已有 | `append_event` 只追加，带 seq/channel/visibility/canon |
| LLM 只提议 | ⚠️ 部分 | 工具层已约束；但 AI 叙事默认 `canon=True`，未校验即成事实 |
| Effect 账本 / 派生状态 | ❌ 缺失 | 状态直接覆写 JSON，无 replay/rebuild |
| 特质与 modifier 模型 | ❌ 缺失 | 当前 `inventory` 只是角色卡字符串数组 |
| 裁决链路快照 | ⚠️ 部分 | `turn_snapshot` 有 tool_calls，但没有“提议→裁决→事件 ID”完整链 |
| 世界线 / 分支标注 | ❌ 缺失 | 事件无 branch/worldline 字段 |

## 7. 分阶段落地建议

### P0：契约前置（在测试与飞轮之前）

- 明确“叙事不得直接改状态”；AI 叙事默认标记为非 canon，或至少标记为 proposed；
- 用现有 `ToolRegistry` 增加状态变更工具，不新建总线；
- 定义 `EffectProposal` / `EffectVerdict` 与 `effect.*` 事件；
- 增加断言：LLM 直接写状态必须失败；越界/重复提议必须被拒；
- 调试快照记录裁决链。

### P1：与测试、飞轮同期

- 账本回放一致性：实时状态 == 重放状态；
- 属性上下限、叠加、幂等、作用域断言；
- 诊断指标：裁决通过率、拒绝原因分布、无事件状态变更次数（必须为 0）。

### P2：自定义模式阶段

- 特质 taxonomy、道具内容、数据驱动效果定义；
- 次要节点的软提议接入；
- 关键道具与节点伴生发放。

### P3：按需引入

- 效果总线（模式三）；
- 状态真源改为账本派生（模式四）；
- 世界线标注与分支回滚。

## 8. 测评断言（草案）

| 用例 | 期望 |
| --- | --- |
| LLM 叙事直接声称“你掉了 5 点血” | 状态不变；无 `effect.applied`；可标记 `narration.flagged` |
| LLM 调用状态工具且参数合法 | 状态变更；写入 `effect.applied`；快照记录裁决链 |
| 提议超出属性上限 | 拒绝或 clamp；写入 `effect.rejected` / 修正后的 applied |
| 重复 `idempotency_key` | 第二次不应用；返回首次事件 ID |
| 重复获得同一特质 | 拒绝；不产生重复 trait |
| 关键节点陷阱 | 引擎自动扣血；叙事只描写结果 |
| 回放账本 | 得到的状态与实时状态一致 |
| 本局限定效果退出房间 | 效果回滚；事件记录 |

## 9. 待决策

- [ ] 叙事是否默认 `canon=false`，还是保留 canon 但增加“事实校验通过”字段；
- [ ] 模式三效果总线何时引入，触发条件是什么；
- [ ] 状态真源是否最终改为账本派生，还是保留 `state_json` + 可重放校验；
- [ ] 特质的分类、上限、冲突规则；
- [ ] 属性变更是否允许由玩家直接发起（而非仅 LLM 提议）；
- [ ] 世界线字段现在就加，还是等分支玩法确定后再加成本最低。

## 10. 一句话总结

让 LLM 负责发现和提议变更（它擅长这个），让引擎负责裁决、执行和记账
（它必须擅长这个）；关键节点提供硬性触发器，次要节点提供软性提议空间，
账本保证一切可追溯。这样事件和道具才能真正“影响”玩家属性与特质，
而不是仅仅在故事里“被提到”。
