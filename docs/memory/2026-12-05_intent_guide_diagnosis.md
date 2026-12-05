# 意图分类、五级引导与只读诊断（2026-12-05）

## 目标

接续 `2026-12-05_debug_snapshot.md` 的“下一步 1–3”，在不改变路由、检定、
叙事和提示内容的前提下，把单回合快照升级为可诊断数据：

1. 轻量意图分类：规则 + 成功工具信号，不增加 LLM 调用；
2. 引导策略枚举与尝试次数：同一节点连续提示可被识别；
3. 只读诊断接口：把快照压成路由/引导/RAG/一致性/图结构结论。

## 1. 意图分类

模块：`app/application/intent_classifier.py`。

- 标签：`combat / investigate / social / move / skill / item / rest / other`。
- 关键词权重：多字词 2–3，单字 1；同分时取关键词出现更早的标签。
- 工具信号：只统计**执行成功**的 `check` / `move_token` / `rest`；
  `check` 的 `kind=attack` 或战斗类技能映射到 `combat`，其余映射到 `skill`。
- 输出：标签、置信度（0–0.95）、命中信号、前三个备选标签。
- 开局固定 `session_start`；提问作答也会分类其选项/自由文本。
- 快照新增 `entry_kind`，保留入口类型，不再把入口与语义混在一个字段。

示例：

| 输入 | 标签 | 主要信号 |
| --- | --- | --- |
| 我举枪射击那个黑影 | combat | 射击 |
| 我检查书桌上的日记 | investigate | 检查、查 |
| 我试图说服守塔人 | social | 说服 |
| 我前往钟楼 | move | 前往 |
| 我潜行绕过守卫 | skill | 潜行 |
| 我点燃煤油灯 | item | 点燃 |
| 我在原地等待 | rest | 原地、等待 |

## 2. 五级引导策略

模块：`app/application/guide_policy.py`。

| 次数（0 起） | 策略 | 文本来源 |
| --- | --- | --- |
| 有 narrative 末尾提示 | `nudge` | 该提示原文 |
| 0 | `standard` | `guidance.standard` |
| 1 | `story` | `guidance.story` |
| 2 | `spotlight` | `当前目标是「节点标题」。` + story/standard |
| 3+ | `escalate` | `guidance.hardcore` → story → standard |

- 次数按节点存放在 `state.guide_attempts`；节点推进时清零。
- 每次提示写 `hint.offered` 事件，带 `guide_strategy / guide_attempt`。
- 达到 `GUIDE_REPLAN_THRESHOLD`（默认 3）后，同一节点只写一次
  `guide.exhausted` 事件；**不自动重规划**，只作为诊断信号。
- 内部状态 `guide_attempts / guide_last / guide_alerted` 不返回给前端。
- 快照记录 `guide_strategy`、`guide_attempt_count`，`extra.guide` 另含
  `exhausted / turns_since_progress`。

## 3. 只读诊断

模块：`app/application/diagnosis_service.py`，接口：

```text
GET /api/v1/rooms/{room_id}/diagnosis?profile_id=<host>&limit=100
```

只对房主开放；读取 TurnSnapshot，不调用 LLM，不写库。输出：

- `status`：`ok / attention / critical`；
- `metrics`：回合数、入口分布、意图分布、路由来源、无结算/重复、
  LLM 主动结算 vs 服务端兜底、fallback、工具失败、最大引导次数、
  RAG 空召回回合、图结构摘要；
- `findings`：按严重度排序，带 `code / severity / message / turn_ids / evidence`。

已覆盖的检查：

| 检查 | code | 触发 |
| --- | --- | --- |
| LLM 降级 | `llm.fallback` | 任意回合 fallback |
| 工具失败 | `llm.tool_failure` | 任意 `ok=false` 工具调用 |
| 叙事护栏 | `llm.narration_flagged` | 快照 `guard_issues` 非空 |
| 无结算 | `routing.no_resolution` | ≥2 个行动回合无结算；比例 ≥50% 升为 warning |
| 重复行动 | `routing.repeated_action` | 1 次 info，≥3 次 warning |
| 服务端兜底 | `routing.auto_resolution` | auto 次数 > llm 次数 |
| 引导失效 | `guide.loop` | 单节点提示次数 ≥ 阈值 |
| RAG 空召回 | `rag.empty_retrieval` | ≥3 个调查/社交/技能回合且占比 ≥50% |
| 不可达节点 | `graph.unreachable_nodes` | 最新图检查非空 |
| 环 | `graph.cycles` | 最新图检查非空 |
| 无结局 | `graph.no_endings` | 图检查有数据但 `ending_count=0` |

## 测试

- `tests/test_intent_and_guide.py`：7 类意图、成功/失败工具信号、空输入、
  五级策略顺序、提示文本来源。
- `tests/test_diagnosis.py`：引导升级序列与耗尽事件、房间级诊断、
  合成快照的 fallback/工具失败/图结构告警、空快照。
- `tests/test_debug_snapshot.py` 更新为 `entry_kind` + 语义意图断言。

全量：**216 passed**。

## 边界

- 意图是规则分类，复合行动只取最显著的一类；不做置信度校准。
- 诊断是确定性规则，不理解叙事语义；不自动重规划。
- 引导文本只复用内容包 `guidance`，不生成新提示。
- 语义结局可达性、重规划执行仍是下一步。
