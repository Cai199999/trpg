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

| 模式 | 玩家输入 | 选项占比 | 选项决策 P50 | 节点进入 | 节点推进率 | 自动兜底 | 其中开场 Tokens | 单回合 Tokens | 整局 Tokens | 反馈均分 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| AI GM | 6 | 0% | - | 5 | 67% | 0% | 4,003 | 10,160 | 64,963 | 4.5 |
| 房主 GM | 7 | 14% | 1743 ms | 5 | 67% | 0% | 4,890 | 10,848 | 69,980 | 4.5 |

- 2/2 完局，0 泄露、0 fallback、0 LLM 错误。
- 房主 GM 局自然触发 `ask_player`；题目、作答、触发行动共享同一 `turn_id`，
  `question_prompt` 与 `option` 行可一一配对。
- GM 辅助面板被调用 1 次，GM 通过“发送此条消息”采纳，采纳率 100%。
- 开局 `start` 的 token 已单独落行；逐行 token 之和现在与整局 token 完全一致
  （64,963 / 69,980）。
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

## 三个房子：独立部署与禁止跨模式

### 独立数据库

- `APP_MODE=coc|dnd|custom`：当前进程只服务一个游戏。
- 未显式设置 `MODE_DATABASE_URL` 时，自动使用 `data/trpg_<mode>.db`。
- 三个模式可以各跑一个进程、各用一个 SQLite，互不共享房间/角色/埋点。

```bash
APP_MODE=coc    python -m uvicorn app.main:app --port 8901
APP_MODE=dnd    python -m uvicorn app.main:app --port 8902
APP_MODE=custom python -m uvicorn app.main:app --port 8903
```

### 禁止跨模式

- `ensure_profile_mode(profile, ruleset_id)`：
  - 独立部署下，档案 slot 必须等于 `APP_MODE`；
  - 官方 slot（coc/dnd/custom）必须与房间规则一致；
  - 独立部署下，房间规则必须等于 `APP_MODE`。
- 覆盖 `create_room`、`join_room`、`ProfileService`、`LobbyService`、
  `CharacterService._resolve`。
- 错误码：`PROFILE_MODE_MISMATCH`、`MODE_DEPLOYMENT_MISMATCH`。
- 非官方 slot（如测试用的 `test2`）不参与 slot–规则匹配，但独立部署下仍会被
  `APP_MODE` 拒绝。

## 带暗线角色的真实 E2E（先只做 CoC）

- 新增 CoC 预制卡 `reporter_secret`（`core_coc7e/pregens/reporter_secret.json`），
  `state_json.secret_line = "我其实在钟楼里见过那个失踪的人，是我把他引进去的。"`。
- custom 的临时暗线预制卡已移除；目前只有 CoC 有暗线角色。
- E2E：`--secret-character --scenario coc --app-mode coc` 使用该卡，并在开局后：
  1. 通过规则工具 `open_secret_thread` 开启暗线；
  2. 真实模型下进入 `agent_job` outbox，由 worker 异步生成首条私聊；
  3. 玩家私聊明确作答；
  4. worker 处理回复并回填 token；
  5. 检查暗线结算、0 泄露、`secret_tokens > 0`。
- 隐私修复：
  - 暗线选择“承认”不再自动生成 `secret.shared` 到桌面；
    只有玩家显式调用 `share_secret` 才公开。
  - 真实模型私聊回复若逐字包含 `secret_line`，会被 `_sanitize_private` 替换。

### 真实 DeepSeek 结果（CoC 独立房子，1 局/模式）

| 模式 | 完成 | 暗线 | 暗线 token | 整局 token | 泄露 | 检查 |
| --- | --- | --- | --- | --- | --- | --- |
| AI GM | ✅ | 1 轮结算 | 552 | 76,427 | 0 | 全通过 |
| 房主 GM | ✅ | 1 轮结算 | 520 | 81,840 | 0 | 全通过 |

- `APP_MODE=coc`，数据库 `house_coc_*.db`。
- `secret_opens=1`、`secret_replies=1`、`secret_tokens_recorded=True`。
- CoC / DnD / custom 独立房子 Mock E2E 均 2/2 完局。

## 三个 Agent 的独立调试

### a. 显式 `ModeAgentConfig`

`app/application/mode_agent.py`：

- `ModeAgentConfig`：`mode`、`label`、`ruleset_id`、`content_pack_hint`、
  `prompt_background`、`debug_enabled`、`graveyard`、`default_tags`。
- `MODE_AGENT_CONFIGS`：coc / dnd / custom 三份显式配置。
- `describe(ruleset, pack)`：返回配置 + 当前规则引擎的 `tool_catalog`
  （工具名与描述）。
- `ContextService` 的 `agent_background` 改为从该配置读取，不再散落查表。

调试入口：

```text
GET /api/v1/mode-agents                      # 三份模式配置
GET /api/v1/rooms/{id}/agent-config?profile_id=<host>
                                             # 房间级配置 + 工具目录
```

### b. agent-trace 过滤

`GET /api/v1/rooms/{id}/agent-trace` 新增：

- `ruleset_mode=coc|dnd|custom`：模式不匹配返回空列表；
- `event_type=agent.tool_call` 等：只返回指定事件；
- `turn_id=...`：只返回该回合的事件与交互行；
- `include_interactions=false`：只看业务事件。

返回项带 `kind=event|interaction`；交互行同时有
`type=interaction.<input_type>`，兼容旧调用方按 `type` 过滤。

### c. 可分离的 worker / E2E

- `AgentJobWorker(ruleset_mode=...)` 只领取对应规则房间的 `agent_job`。
- `scripts/agent_worker.py --ruleset-mode coc|dnd|custom` 可启动三个独立 worker。
- `AGENT_WORKER_MODE` 可给进程内 worker 设定默认模式。
- E2E 可 `--scenario coc|dnd|custom` 分进程跑，也可 `--scenario all` 同报告对照。
- 三个 Agent 仍共享 `GameService` / `ToolRegistry` 代码，但配置、埋点、
  trace、worker 任务都已能按模式切开。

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
| 开局 token 归属 | ✅ | 写 `session_start` 行，逐行 token 与整局一致 |
| 暗线 worker token 归属 | ✅ | worker 处理完回填 `secret_reply` / `secret_open` 行 |
| 每模式独立配置 | ✅ | `ModeAgentConfig` + `/mode-agents` + `/agent-config` |
| agent-trace 按模式过滤 | ✅ | `ruleset_mode / event_type / turn_id` |
| worker 按模式分离 | ✅ | `--ruleset-mode` 独立进程 |

## 测试

`tests/test_analytics.py` 覆盖：

- 行动埋点、哈希不落原始 ID、耗时/seq/编辑次数/规则维度；
- 开局 `node_enter`、单回合 `llm_calls`；
- 选项作答的选项列表/序号/决策耗时；
- `question_prompt`、行动、作答共享 `turn_id`；
- GM 辅助采纳率；
- 反馈写入与聚合、重复提交 upsert、非法分数拒绝、非房主拒绝；
- 暗线回复只落元数据，内容与选项原文为空；
- 暗线 worker token 回填；
- `ANALYTICS_ENABLED=false` 时不写埋点、反馈返回 `ANALYTICS_DISABLED`。

`tests/test_mode_agent.py` 覆盖：

- 三份 `ModeAgentConfig` 与 prompt/调试开关；
- 房间级配置与规则引擎工具目录；
- agent-trace 按 `ruleset_mode / event_type / turn_id` 过滤；
- worker 按 `ruleset_mode` 只领取对应房间的任务。

## 仍需注意

- `edit_count` 是前端 `input` 事件次数，不等于“提交前修改了几次草稿”。
- GM 采纳率只有在 UI 通过“发送此条消息”发送时才准确；手写旁白不计采纳。
- 三个 Agent 仍共用同一套 `GameService` / `ToolRegistry` 代码；
  独立部署模式下各自有进程与 SQLite，但代码与镜像相同。
- 独立房子的账号是各库独立的：同一个邮箱在三个房子里需要分别注册。
- 带暗线的预制卡目前只做了 custom；CoC/DnD 若要跑暗线 E2E 需各加一张。
- 真实模型夜间批量评测仍需按 `2026-12-04_modes_e2e.md` 的分层方案执行，
  并用 30 局以上的样本报告置信区间。
