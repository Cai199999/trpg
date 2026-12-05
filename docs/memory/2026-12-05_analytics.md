# 交互埋点、赛后反馈与量化报表（2026-12-05）

## 目标

把 `2026-12-04_modes_e2e.md` 里的量化方案落地：
在不污染业务事件日志、不泄露暗线内容的前提下，记录玩家输入、选项、耗时、
系统反馈与赛后主观评分，并让 E2E 直接输出行为/体验指标。

## 数据模型（迁移 0012–0014）

### `interaction_event`

与 `event` 解耦的结构化行为日志：

- 房间/模式：`room_id`、`mode`（`ai_gm` / `host_gm`）。
- **三个游戏维度**：`ruleset_mode`（`coc` / `dnd` / `custom`）、`ruleset_id`、
  `content_pack_id`、`module_id`，用于按 Agent 分开调试。
- 回合与节点：`turn_id`（行动 + 它触发的提问共享）、`node_id`、
  `source_id`（题目 ID、暗线线程 ID 或上一个节点）。
- 输入：`input_type`、`action_text`、`options_json`、`selected_option`、
  `selected_index`、`edit_count`。
- 耗时：`decision_ms`（服务端展示到作答）、`client_decision_ms`（客户端自报）、
  `response_ms`（服务端处理）。
- 反馈结果：`narration_seq`、`check_outcome`（检定四态）、`node_resolved`、
  `resolution_source`（`llm` / `auto`）、`auto_resolved`、`fallback`、`repeated`。
- 成本：`llm_calls`、`prompt_tokens`、`completion_tokens`、`total_tokens`（单回合）。
- GM 采纳：`assist_seq` 指向被采纳的 `gm.assist` 事件。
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
| 节点进入 | `node_enter` | 开局首节点与每次 `resolve_node` 后的新节点 |
| 题目展示 | `question_prompt` | 题目 ID、选项列表、节点、turn_id |
| 玩家行动 | `free_text` / `quick_action` | 原文、节点、编辑次数、客户端/服务端耗时、检定、推进、fallback、重复、token |
| AI 提问作答 | `option` / `free_text` | 选项列表、序号、选中项、展示→作答耗时、客户端耗时 |
| 暗线回复 | `secret_reply` | 只记线程 ID、选项序号、耗时；不记原文与选项文本 |
| GM AI 辅助 | `gm_assist` | 只记次数/耗时/节点与事件 seq，不记提问内容 |
| GM 旁白 | `gm_narration` | 只记次数/耗时/节点/采纳的 assist_seq，正文已在公开事件 |
| 赛后反馈 | `feedback` 表 | 维度、分数、可选评论；前端赛后表单已接入 |

### 耗时口径

- `decision_ms`：题目 `asked_at`（写入 pending_question）到玩家提交的墙钟时间。
- `client_decision_ms`：前端自己的起笔/展示计时，用于对照网络与服务端延迟。
- `response_ms`：服务端处理一次请求的耗时。

### 节点推进来源

- `resolve_node` 工具结果带 `auto`：`auto=True` 表示服务端确定性兜底，
  否则是 LLM 主动结算。
- `resolution_source=llm / auto`；没有推进的回合为空。
- 报表因此可以区分“Agent 正常推进”和“服务端兜底救场”。

### 单回合 token

- 行动回合的 `plan` 与 `narrate` 两次 LLM 调用分别读 `LLMResult.usage`，
  求和写入 `llm_calls / prompt_tokens / completion_tokens / total_tokens`。
- 开局 `start` 的 LLM 调用不在某个 action 行内，仍只体现在整局 E2E 汇总里。
- 暗线 worker 的异步模型调用暂未回写到 interaction_event。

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

`--scenario all` 会在同一个独立 SQLite 里依次跑
`custom / coc / dnd` × `ai_gm / host_gm`，报告按 `scenario:mode` 分组，
方便把三个相似游戏放在同一张表里对照，又不会混成一个均值。

报告新增：

- 玩家输入数、选项占比、自由输入占比、平均编辑次数；
- 选项决策 P50（服务端）与客户端决策 P50；
- 节点进入次数、节点推进率、**自动兜底率**、重复率、fallback 交互率；
- 检定四态分布；
- 单次行动 token、LLM 调用数、整局 token；
- AI 辅助次数 / GM 旁白次数 / **采纳率** / 暗线回复次数；
- 反馈均分与分维度均分。

### Mock 回归结果（1 局/模式）

| 模式 | 玩家输入 | 选项占比 | 节点推进率 | 检定分布 | 反馈均分 | AI辅助/GM旁白 |
| --- | --- | --- | --- | --- | --- | --- |
| AI GM | 6 | 0% | 67% | failure 3 / success 2 | 4.5 | 0/0 |
| 房主 GM | 6 | 0% | 67% | failure 4 / success 1 | 4.5 | 1/1 |

Mock 场景没有触发 `ask_player`，因此选项占比为 0；选项/决策耗时链路由
`tests/test_analytics.py` 的 `AskPlayerLLM` 用例覆盖。

### 真实 DeepSeek 结果（2026-12-05 最新一轮，1 局/模式）

| 模式 | 回合 | 玩家输入 | 选项占比 | 选项决策 P50 | 节点进入 | 节点推进率 | 自动兜底 | 单回合 Tokens | 整局 Tokens | 反馈均分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AI GM | 7 | 7 | 14% | 1655 ms | 5 | 67% | 0% | 10,079 | 64,514 | 4.5 |
| 房主 GM | 7 | 7 | 14% | 1803 ms | 5 | 67% | 0% | 10,962 | 70,702 | 4.5 |

- 2/2 完局，0 泄露、0 fallback、0 LLM 错误。
- 两种模式都自然触发了 `ask_player`；题目、作答、触发行动共享同一 `turn_id`，
  `question_prompt` 与 `option` 行可一一配对。
- GM 辅助面板被调用 1 次，GM 通过“发送此条消息”采纳，采纳率 100%。
- 逐行 token 之和（60,475 / 65,772）小于整局 token，差额来自开局 `start` 调用；
  单回合记录本身准确。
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

## 细分项完成情况

| 之前列出的缺口 | 状态 | 实现 |
| --- | --- | --- |
| AI 建议是否被采纳 | ✅ | 题目选项用 `option_rate`；GM 旁白用 `assist_seq` 计算 `assist_adoption_rate` |
| 选项修改/重试次数 | ✅ | 前端计 `edit_count`，玩家输入行落库 |
| 自由行动客户端耗时 | ✅ | 前端起笔计时，`client_elapsed_ms` → `client_decision_ms` |
| 节点进入独立埋点 | ✅ | 开局与 `resolve_node` 后写 `node_enter` 行 |
| 单次行动 token | ✅ | `plan` + `narrate` 的 `usage` 求和落行 |
| 赛后反馈前端表单 | ✅ | 结局后显示 5 维评分 + 评论，调用 `/feedback` |
| 行动与提问同 turn_id | ✅ | `GameContext.turn_id` → `pending_question` → 作答行 |
| 自动兜底 vs LLM 主动结算 | ✅ | `resolution_source` / `auto_resolved`，由工具结果 `auto` 标记 |

## 测试

`tests/test_analytics.py` 覆盖：

- 行动埋点、哈希不落原始 ID、耗时/seq/编辑次数/规则维度；
- 开局 `node_enter`、单回合 `llm_calls`；
- 选项作答的选项列表/序号/决策耗时；
- `question_prompt`、行动、作答共享 `turn_id`；
- GM 辅助采纳率；
- 反馈写入与聚合、重复提交 upsert、非法分数拒绝、非房主拒绝；
- 暗线回复只落元数据，内容与选项原文为空；
- `ANALYTICS_ENABLED=false` 时不写埋点、反馈返回 `ANALYTICS_DISABLED`。

## 仍需注意

- 开局 `start` 的 LLM token、暗线 worker 的异步 token 还不在单行埋点里；
  整局 E2E 汇总仍包含它们，因此“逐行 token 之和”会小于“整局 token”。
- `edit_count` 是前端 `input` 事件次数，不等于“提交前修改了几次草稿”。
- GM 采纳率只有在 UI 通过“发送此条消息”发送时才准确；手写旁白不计采纳。
- 三个规则的 Agent 目前仍共用 `GameService` / `ToolRegistry`，
  通过 `ruleset_mode + ruleset_id + content_pack_id` 在埋点里区分；
  真正的独立进程/独立配置中心尚未拆分。
- API 仍未硬校验 `profile.slot` 与房间规则模式一致；普通 UI 不会跨模式，
  但直接调接口可以。
- 真实模型夜间批量评测仍需按 `2026-12-04_modes_e2e.md` 的分层方案执行，
  并用 30 局以上的样本报告置信区间。
