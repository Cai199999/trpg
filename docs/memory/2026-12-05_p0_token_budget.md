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

下一轮最值得砍：

1. `start` 阶段不需要工具目录，可在非 plan 阶段移除 tools（单次约省 1,108）；
2. `messages` 在 plan 1,318 / narrate 1,151：改为“最近 4 条全文 + 更早摘要”，
   而不是固定最近 12 条；
3. `retrieval` 445–480：与 messages 去重，并按节点相关性收紧 top-k；
4. `context.ruleset` 1,569 含完整工具目录，可拆分“规则片段”和“按需工具描述”。

## 可检测性

- L8 新增信号 `Prompt 分段预算样本`：`snapshot:prompt_sections_samples`；
- 首次状态：36 通过、0 警告、3 项 n/a（缺失败/NPC/意图样本）；
- 全量：**247 passed**；11 层 / 79 模块 / 39 项信号。

## 边界

- 估算是启发式，不是模型 tokenizer 的精确计数；
- 故事草稿/角色 Agent/暗线只加了 `max_tokens`，尚未做分段统计；
- 真实模型的分段样本需要跑一局后才能进入数据；Mock 的 module 含脚本，不代表真实成本；
- 下一步 P1：用真实模型跑 1–2 局，确认最大头后再做世界书/检索/摘要的定向瘦身。
