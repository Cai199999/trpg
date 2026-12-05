# P0：按阶段预算与 Prompt 分段统计（2026-12-05）

## 目标

先把“单轮爆 token / 不知道钱花在哪”变成可配置、可观测：

1. 规划、叙事、开局、故事草稿、角色 Agent、暗线分别限制输出 token；
2. 每次 LLM 调用的输入拆成系统提示段与上下文段，写入回合快照；
3. 提供一个 CLI，直接看每阶段平均估算 token 与最大头。

## 预算隔离

配置（`.env.example` 同名）：

| 配置 | 默认 | 用途 |
| --- | --- | --- |
| `LLM_PLAN_MAX_TOKENS` | 1024 | 工具规划，只输出 JSON tool_calls |
| `LLM_NARRATE_MAX_TOKENS` | 1024 | 单回合叙事；当前实际 completion 约 160–180 |
| `LLM_START_MAX_TOKENS` | 1024 | 开局叙事 |
| `LLM_STORY_DRAFT_MAX_TOKENS` | 2048 | 建房时的故事 draft |
| `LLM_CHARACTER_MAX_TOKENS` | 1024 | 角色 Agent 多轮建议 |
| `LLM_SECRET_MAX_TOKENS` | 512 | 暗线线程首聊/回复 |
| `LLM_TEMPERATURE` | 0.7 | 主客户端温度 |
| `LLM_TIMEOUT_SECONDS` | 30 | 主客户端超时 |

- `openai_compat` 按 `context.phase` 选择预算；
- 故事草稿、角色 Agent、暗线线程是独立 httpx 调用，已在各自 payload 加 `max_tokens`；
- JSON 格式错误仍只重试一次，重试沿用同一预算。

## Prompt 分段统计

模块：

- `app/domain/token_budget.py`：中文约 1 token/字、非中文约 4 字符/token 的估算；
- `app/application/prompt_metrics.py`：按 context 顶层字段估算；
- `openai_compat.build_system_prompt_with_sections`：返回系统提示与
  `base / ruleset / background / keeper / tools / story_tags / phase` 各段估算。

每次 plan/narrate/start 写入 TurnSnapshot：

```json
"extra": {
  "prompt_sections": {
    "plan": {
      "system": {"base": 300, "ruleset": 900, "tools": 700, "...": 0},
      "context": {"module": 2000, "world": 500, "messages": 300, "...": 0},
      "system_total": 2000,
      "user_total": 2500,
      "estimated_total": 4500
    },
    "narrate": {"...": 0}
  }
}
```

Mock 模型没有客户端分段，GameService 会退化为只估算 context；
真实模型会带完整 system/context 分段。

## 汇总入口

```bash
python scripts/prompt_budget.py
python scripts/prompt_budget.py --db data/eval/eval_xxx.db --limit 200
python scripts/prompt_budget.py --json
```

默认扫描 `data/trpg*.db`；E2E 的数据库在 `data/eval/`，需要显式 `--db`。

## 首次测量（Mock E2E，custom 灯塔）

| 阶段 | 调用 | 平均估算 token | 最大头 |
| --- | --- | --- | --- |
| plan | 6 | 4993.2 | module 2092、ruleset 1036、world 498、messages 293 |
| narrate | 6 | 4462.5 | module 2092、world 511、messages 306、retrieval 227 |
| start | 1 | 4343.0 | module 2092、ruleset 1036、world 492、scene 152 |

说明：

- Mock 的 `module` 含 `mock_script`，真实模型不注入该字段，真实 module 会明显更小；
- `ruleset` 在 plan 阶段含完整工具目录（约 1036），narrate 阶段不注入工具目录（约 221），
  说明按阶段裁剪已经生效；
- 真实模型下一局应重点看 `world / messages / retrieval / story_bible` 是否还有可压缩空间。

## 真实模型验证（2026-12-05，CoC 1 局）

命令：

```bash
python scripts/eval_e2e.py --provider openai_compatible --scenario coc --repeats 1
python scripts/prompt_budget.py --db data/eval/eval_20261205_152349.db
```

结果：

| 指标 | 数值 |
| --- | --- |
| 完局率 | 100%（6 回合） |
| 耗时 | 22.9 s |
| 总 token | 86,019 |
| Prompt / Completion | 83,166 / 2,853 |
| LLM 错误 / Fallback / 泄露 / 工具失败 | 0 / 0 / 0 / 0 |
| 自动推进 | 1 |

Prompt 分段：

| 阶段 | 平均估算 token | 最大头 |
| --- | --- | --- |
| plan | 7,556.7 | ruleset 1569、messages 1318、tools 1108、base 594、world 539 |
| narrate | 5,369.0 | messages 1151、base 594、world 548、retrieval 480、keeper 291 |
| start | 5,500.0 | ruleset 1569、tools 1108、base 594、world 524、keeper 291 |

- 单次行动实际 prompt 平均 **12,922**，估算 **12,925**，误差 <0.1%，估算器可用于定位瓶颈。
- 相比旧记录 145,536 token，本局 86,019 token；但 completion 只有 2,853，
  说明主要降幅来自此前的上下文压缩与 CoC NPC 信息过滤，`max_tokens` 主要起上限保护作用。

## P1 定向瘦身（同日续做）

基于上面的真实分段，做了四项不改变规则/路由的裁剪：

1. **用户消息去重**：`system_prompt`、`agent_background`、`tool_catalog`、
   `keeper` 已放在 system 消息里，不再在 user JSON 中重复；
2. **start 阶段移除工具目录**：开局只叙事，不调用工具；
3. **messages 分层**：最近 4 条保留全文，更早窗口内消息压成 80 字摘要，
   总窗口仍为 12 条；
4. **retrieval 去重 + 收紧**：与最近消息重复的检索项剔除；
   `RETRIEVAL_TOP_K` 5→4、`RETRIEVAL_CONTEXT_BUDGET` 800→700。

同场景真实模型复测（CoC 1 局 / 6 回合）：

| 指标 | P1 前 | P1 后 | 变化 |
| --- | --- | --- | --- |
| 总 token | 86,019 | **59,906** | -30.4% |
| Prompt | 83,166 | 57,497 | -30.9% |
| Completion | 2,853 | 2,409 | -15.6% |
| 耗时 | 22.9 s | 20.5 s | -10.5% |
| 单次行动实际 prompt 均值 | 12,922 | **9,117** | -29.5% |
| plan 估算 | 7,557 | 4,780 | -36.7% |
| narrate 估算 | 5,369 | 3,986 | -25.8% |
| start 估算 | 5,500 | 2,645 | -51.9% |

分段变化：

- `context.messages`：plan 1,318→649、narrate 1,151→668；
- `context.ruleset` 不再进入前列（重复内容已移除）；
- `retrieval` 不再进入前列（去重后多数与最近消息重合）；
- 当前 plan 最大头是 `system.tools=1108`，narrate 是 `context.messages≈668`
  与 `system.base=594`。

质量：0 LLM 错误、0 fallback、0 泄露、0 工具失败、0 自动推进。

## P2 工具目录紧凑化（同日续做）

`system.tools` 是 plan 阶段的最大单段（1,108）。改为紧凑签名：

```text
- coc_check(kind:skill|characteristic, skill:str, difficulty?:regular|hard|extreme)
```

- 只保留参数名、类型、枚举、是否可选；服务端仍做完整 JSON Schema 校验；
- `LLM_COMPACT_TOOL_CATALOG=true` 可回退到完整 JSON Schema；
- 描述仍保留，用于工具选择。

同场景真实模型复测（CoC 1 局 / 6 回合）：

| 指标 | P1 后 | P2 后 | 变化 |
| --- | --- | --- | --- |
| 总 token | 59,906 | **58,175** | -2.9% |
| Prompt | 57,497 | 55,442 | -3.6% |
| 单次行动 prompt 均值 | 9,117 | **8,774** | -3.8% |
| `system.tools` | 1,108 | **645** | -41.8% |
| plan 估算 | 4,780 | 4,363 | -8.7% |

质量：100% 完局，0 fallback、0 泄露、0 工具失败、0 自动推进。
耗时 23.7 s（上一局 20.5 s），单局波动不足以判断优劣。

当前剩余最大头：

- plan：messages 683、tools 645、base 594、world 541、other 299、keeper 279；
- narrate：messages 684、base 594、world 556、other 325、keeper 279、character 245；
- start：base 594、world 527、other 285、keeper 279、character 245、scene 161。

下一步可做但收益递减：从 user JSON 去掉 `context_meta`（约 100–150）、
`world.opening` 只在开局注入、按意图裁剪工具描述；不建议再动
`system.base` 与守秘人契约，它们承担行为约束。

## P3 用户消息去重（同日续做）

只改真实模型链路 `_user_context`，Mock 不受影响：

| 字段 | 处理 | 理由 |
| --- | --- | --- |
| `context_meta` | 移除 | 纯诊断数据（消息条数/预算/检索计数），模型不需要 |
| `run_sheet` | 移除 | Mock/适配器专用；真实模型所需 id/title/premise/opening 已由 module/world/state 提供 |
| `world.opening` | 仅 start 保留 | 开局后开场白已是 messages 的第一条叙事 |
| `world.premise` | 移除 | 与 `story_bible.premise` 重复 |
| `ruleset.license` | 移除 | 许可证元数据不参与叙事 |

同场景真实模型复测（CoC 1 局 / 6 回合）：

| 指标 | P2 后 | P3 后 | 变化 |
| --- | --- | --- | --- |
| 总 token | 58,175 | **51,212** | -12.0% |
| Prompt | 55,442 | 48,895 | -11.8% |
| 单次行动 prompt 均值 | 8,774 | **6,985** | -20.4% |
| plan 估算 | 4,363 | **3,822** | -12.4% |
| narrate 估算 | 4,079 | **3,565** | -12.6% |
| start 估算 | 2,649 | **2,289** | -13.6% |

分段变化：plan 的 `context.other`（299）不再出现、`world` 541→405；
narrate `world` 556→419；start `world` 527→483（仍保留 opening）。
单局叙事长度不同会带来波动，趋势与去重字段量级一致。

质量：100% 完局（结局「割断钟绳」），0 LLM 错误、0 fallback、
0 泄露、0 重复行动、0 自动推进；13 次工具调用，耗时 21.0 s。

验证：`tests/test_prompt_metrics.py` 新增 2 条去重测试；全量 **271 passed**。

## P4 按意图裁剪工具目录（同日续做）

`system.tools` 是 plan 阶段剩余的最大单段（645），但 14 个工具里
多数与本回合意图无关。处理分两层：

1. **短描述**：`ToolSpec` 新增可选 `brief`，CoC 14 个工具全部补齐；
   紧凑目录优先渲染 `brief`（397 → 217 token），完整 `description`
   仍保留在规则系统中。
2. **意图裁剪**：GameService 在 plan 前按玩家原文做一次确定性意图判断
   （`classify_intent(text)`，不增加 LLM 调用），写入 `player_intent`；
   prompt 层据此只展开“意图相关 + 通用”工具的描述：
   - 通用：`roll_dice`、`resolve_node`、`ask_player`、`send_gm_message`、
     `open_secret_thread`、`send_gm_note`；
   - combat：attack/damage/sanity/condition/check/save/opposed/first_aid/spell；
   - investigate：check/save/opposed/npc_talk；social 同理；
   - move/skill/item/rest 各有对应片段。
   - 置信度 `< 0.5` 或标签 `other` 时不裁剪，避免弱信号误导。
   - 未展开的工具仍输出名字与参数签名，模型在意外情况下仍可调用。
3. 用户消息去掉已渲染进 system prompt 的 `module.story_tags` /
   `story_source`；`player_intent` 只用于渲染，不进入用户 JSON。

同场景真实模型复测（CoC 1 局 / 6 回合）：

| 指标 | P3 后 | P4 后 | 变化 |
| --- | --- | --- | --- |
| 总 token | 51,212 | **50,701** | -1.0% |
| Prompt | 48,895 | 48,289 | -1.2% |
| 单次 prompt 均值 | 6,985 | **6,898** | -1.2% |
| `system.tools` | 645 | **447** | -30.7% |
| plan 估算 | 3,822 | **3,655** | -4.4% |

说明：工具目录只在 plan 阶段出现（每局约 6 次），所以整体降幅小于
单段降幅。实际动作归类为 investigate / move / other，模型仍正确调用
`npc_talk`、`move_token`、`coc_check`、`resolve_node`。

质量：100% 完局，0 LLM 错误、0 fallback、0 泄露、0 重复行动；
12 次工具调用，耗时 21.2 s。

验证：新增 3 条工具目录/去重测试；全量 **274 passed**。

## 可检测性

- L8 新增信号 `Prompt 分段预算样本`：`snapshot:prompt_sections_samples`；
- 状态：36 通过、0 警告、3 项 n/a（缺失败/NPC/意图样本）；
- 全量：**252 passed**；11 层 / 79 模块 / 39 项信号。

## 边界

- 估算是启发式，不是模型 tokenizer 的精确计数；
- 故事草稿/角色 Agent/暗线只加了 `max_tokens`，尚未做分段统计；
- Mock 的 module 含脚本，不代表真实成本；
- 下一步：`system.tools` 1,108 是 plan 的最大单段，可按意图/阶段裁剪工具描述；
  `system.base` 594、`world` 540、`character` 245 仍可继续压缩；
  completion 2,409 说明 `max_tokens` 目前不是瓶颈。
