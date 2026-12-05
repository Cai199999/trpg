# 交互埋点、赛后反馈与量化报表（2026-12-05）

## 目标

把 `2026-12-04_modes_e2e.md` 里的量化方案落地：
在不污染业务事件日志、不泄露暗线内容的前提下，记录玩家输入、选项、耗时、
系统反馈与赛后主观评分，并让 E2E 直接输出行为/体验指标。

## 数据模型（迁移 0012）

### `interaction_event`

与 `event` 解耦的结构化行为日志：

- 房间/模式：`room_id`、`mode`（`ai_gm` / `host_gm`）。
- 回合与节点：`turn_id`、`node_id`、`source_id`（题目 ID 或暗线线程 ID）。
- 输入：`input_type`、`action_text`、`options_json`、`selected_option`、
  `selected_index`。
- 耗时：`decision_ms`（展示到作答）、`response_ms`（服务端处理）。
- 反馈结果：`narration_seq`、`check_outcome`（检定四态）、`node_resolved`、
  `fallback`、`repeated`。
- 隐私：`profile_id_hash` 只存加盐 SHA-256 前 16 位。

### `feedback`

赛后/节点/检定的主观评分：

- `target_type`：`room` / `node` / `check`。
- `dimension`：`overall`、`coherence`、`pacing`、`npc_consistency`、
  `agency`、`fairness`、`atmosphere`、`replay`。
- `score` 1–5，`comment` 可选（≤2000 字）。

## 写入点

| 环节 | input_type | 记录内容 |
| --- | --- | --- |
| 玩家行动 | `free_text` / `quick_action` | 原文、节点、耗时、检定、推进、fallback、重复 |
| AI 提问作答 | `option` / `free_text` | 选项列表、序号、选中项、展示→作答耗时 |
| 暗线回复 | `secret_reply` | 只记线程 ID、选项序号、耗时；不记原文与选项文本 |
| GM AI 辅助 | `gm_assist` | 只记次数/耗时/节点，不记提问内容 |
| GM 旁白 | `gm_narration` | 只记次数/耗时/节点，正文已在公开事件 |
| 赛后反馈 | `feedback` 表 | 维度、分数、可选评论 |

### 耗时口径

- `decision_ms`：题目 `asked_at`（写入 pending_question）到玩家提交的墙钟时间。
- `response_ms`：服务端处理一次请求的耗时。

### 隐私边界

- 不写邮箱、公开用户 ID；只写加盐档案哈希。
- 暗线只存元数据与序号，不存暗线原文、选项文本、玩家回答。
- GM 辅助/旁白不重复存正文。
- `ANALYTICS_ENABLED=false` 时不写 `interaction_event`，反馈接口返回
  `ANALYTICS_DISABLED`。

## 接口

- `POST /api/v1/rooms/{room_id}/feedback`
  - body：`profile_id`、`target_type`、`target_id`、`dimension`、`score`、`comment`。
  - 要求是房间成员，房间状态为 `playing` 或 `ended`。
- `GET /api/v1/rooms/{room_id}/analytics`
  - 仅房主；返回交互计数、选项/自由输入占比、选项决策 P50/P95、
    检定分布、节点推进率、fallback/重复率、GM 辅助/旁白/暗线次数、
    反馈维度均分与评论数。
  - 不返回任何玩家原文或暗线内容。

## E2E 报表

`scripts/e2e_modes.py` 在结局后：

1. 提交 8 维确定性反馈；
2. 以房主身份读取 `/analytics`；
3. 从 `interaction_event` / `feedback` 直接读库做交叉校验：
   `analytics_api_ok`、`feedback_count_ok`。

报告新增“行为与体验指标”：

- 玩家输入数、选项占比、自由输入占比；
- 选项决策 P50；
- 节点推进率、重复率、fallback 交互率；
- 检定四态分布；
- 反馈均分与分维度均分；
- AI 辅助 / GM 旁白 / 暗线回复次数。

### Mock 回归结果（1 局/模式）

| 模式 | 玩家输入 | 选项占比 | 节点推进率 | 检定分布 | 反馈均分 | AI辅助/GM旁白 |
| --- | --- | --- | --- | --- | --- | --- |
| AI GM | 6 | 0% | 67% | failure 3 / success 2 | 4.5 | 0/0 |
| 房主 GM | 6 | 0% | 67% | failure 4 / success 1 | 4.5 | 1/1 |

Mock 场景没有触发 `ask_player`，因此选项占比为 0；选项/决策耗时链路由
`tests/test_analytics.py` 的 `AskPlayerLLM` 用例覆盖。

### 真实 DeepSeek 结果（2026-12-05，1 局/模式）

| 模式 | 回合 | 玩家输入 | 选项占比 | 选项决策 P50 | 节点推进率 | 检定分布 | Tokens | 反馈均分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AI GM | 7 | 7 | 14% | 1366 ms | 67% | 大失败 1 / 失败 1 / 成功 3 | 63,318 | 4.5 |
| 房主 GM | 6 | 6 | 0% | - | 67% | 失败 2 / 成功 4 | 71,933 | 4.5 |

- 2/2 完局，0 泄露、0 fallback、0 LLM 错误。
- AI GM 局自然触发了 1 次 `ask_player`，报告记录了题目、3 个选项、
  序号 0 与 1366ms 决策耗时。
- `analytics_api_ok` 与 `feedback_count_ok` 在两种模式下均为 True，
  分析接口聚合与数据库明细一致。

### 三规则模式回归（2026-12-05，Mock）

`--scenario custom|coc|dnd` 各跑 1 局/主持模式：

| 场景 | AI GM | 房主 GM | 泄露 | fallback |
| --- | --- | --- | --- | --- |
| custom | ✅ 6 回合 | ✅ 6 回合 | 0 | 0 |
| coc | ✅ 6 回合 | ✅ 6 回合 | 0 | 0 |
| dnd | ✅ 6 回合 | ✅ 6 回合 | 0 | 0 |

修复了一个 E2E 脚本问题：此前无论 `--scenario` 是什么都用 `custom` 档案，
CoC/DnD 的房主大厅按档案 slot 过滤后找不到刚发布的房间，导致 `StopIteration`。
现在 `SCENARIOS` 增加 `profile_slot`，脚本按场景选择 `coc/dnd/custom` 档案。

## 测试

`tests/test_analytics.py` 覆盖：

- 行动埋点、哈希不落原始 ID、耗时/seq 字段；
- 选项作答的选项列表/序号/决策耗时；
- 反馈写入与聚合、非法分数拒绝；
- 暗线回复只落元数据，内容与选项原文为空；
- `ANALYTICS_ENABLED=false` 时不写埋点、反馈返回 `ANALYTICS_DISABLED`。

## 已知边界

- `turn_id` 目前每次输入独立生成，尚未把“一次行动 + 其触发的提问”串成同一回合。
  如需严格配对，可在 `GameContext` 中传递 turn_id。
- 选项“修改次数/重试次数”尚未记录；当前只记录最终提交。
- GM 辅助“采纳率”暂无显式信号，报表只给出辅助次数与 GM 旁白次数；
  若要算采纳率，需要前端在“把建议发到桌上”时带上 `assist_event_id`。
- 反馈目前只有接口与 E2E 调用，还没有前端赛后表单。
- 真实模型夜间批量评测仍需按 `2026-12-04_modes_e2e.md` 的分层方案执行，
  并用 30 局以上的样本报告置信区间。
