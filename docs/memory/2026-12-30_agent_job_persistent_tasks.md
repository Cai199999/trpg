# P0-2 异步任务统一到持久任务边界（2026-12-30）

> 对应演进计划 13.1 P0-2 / 14.7 第 3 项基础。目标：标题 Agent、故事预取、
> 行动选项、故事记忆语义摘要等进程内线程/线程池任务收口到 `agent_job` outbox +
> `AgentJobWorker`，统一优先级、最大重试、超时/租约回收、取消、幂等键与结果持久化，
> 支持进程重启/中断恢复且不重复写房间。

## 1. 持久任务模型（迁移 `0043_agent_job_scheduling`）

`AgentJob` 新增字段：
- `priority`（数值小优先，默认 100；策略按 kind 默认分配）；
- `max_attempts`（默认 3，按 kind 策略）；
- `timeout_seconds`（默认 300，作为租约/超时回收阈值）；
- `idempotency_key` + 唯一约束 `(room_id, kind, idempotency_key)`（MySQL 允许多个 NULL）；
- `cancel_requested`（processing 任务取消标记）；
- `result_json`（任务结果持久化，支持跨进程/重启读取，如预取故事、选项、标题/摘要结果）；
- 索引 `(status, priority, available_at)`。

`TASK_JOB_POLICIES`（`app/application/agent_job_service.py`）数据化优先级/重试/超时：
`story_chain_generate 20/2/600s`、`title_generate 40/2/90s`、`secret_open 50/3/300s`、
`secret_reply 55/3/300s`、`story_memory_summary 60/2/90s`、`story_prefetch 70/1/600s`、
`action_option_generate 80/1/40s`。

## 2. 调度语义与 Worker

- `enqueue(..., priority, max_attempts, timeout_seconds, idempotency_key)`：
  - 同 `(room_id, kind, idempotency_key)` 幂等返回既有任务，并发入队以 savepoint +
    `IntegrityError` 兜底；
  - 时间统一截断到秒，避免 MySQL DATETIME 进位造成任务延迟。
- `AgentJobWorker.run_once()`：
  - 先回收 `processing` 且超过 `timeout_seconds` 的租约：
    `cancel_requested -> cancelled`；`attempts >= max_attempts -> failed`（带超时/租约错误）；
    否则重置 `pending` 并立即参与本轮调度；
  - 仅领取 `pending` 且 `available_at <= now && !cancel_requested`，按
    `(priority asc, id asc)` 排序；条件 UPDATE 认领保证多 Worker 只有一个赢家；
  - 大 JSON 结果列避免 MySQL filesort 内存错误：先按索引选 `id`，再按主键取整行
    （worker 领取、结果列表、预取查询均如此）；
  - 成功写 `result_json` + `done`（若执行中被取消则 `cancelled`）；失败按
    `max_attempts` 有界重试（`30 × attempts` 退避）或进入 `failed` 死信，并继续记录
    A2A requested/retried/responded/feedback 事件。
- 受控同步路径 `run_job_by_id(job_id)`：仅当任务仍 `pending` 时条件认领并执行，
  避免与 worker 重复执行（ActionOption 预热后当回合直接取结果、ActionOption 主路径）。
- `cancel_job(job_id)` / `cancel_room_jobs(room_id, kind=...)`：
  - `pending` 直接 `cancelled`；
  - `processing` 置 `cancel_requested`，回收/完成时标记 `cancelled`。
- API：`GET /api/v1/quality-platform/agent-jobs`（房间/kind/status 过滤）、
  `POST /api/v1/quality-platform/agent-jobs/{job_id}/cancel`。

## 3. 已收口的任务类型

| 任务 | kind / 幂等键 | 执行入口 | 结果 |
|---|---|---|---|
| 标题 Agent | `title_generate` / `title:<room>` | `TitleAgentService.process_job` | 标题/状态/模型；`wait/status` 读持久任务 |
| 故事预取 | `story_prefetch` / `story_prefetch:<room>:<signature>` | `StoryPrefetchService.process_job` 重放 `generate_kwargs` | `result_json.story_data`，开局 `wait` 复用 |
| 行动选项 | `action_option_generate` / `action_option:<cache_key>` | `ActionOptionAgent.process_job` | 选项 dict；`generate` 优先持久任务/受控同步兜底 |
| 故事记忆语义摘要 | `story_memory_summary` / `story_memory:<room>:<level>:<stage>:<scope>:<version>` | `StoryMemoryService.enhance_stage_now` | 版本化摘要结果；`wait/status` 读持久任务 |
| 既有暗线 open/reply、故事链路生成 | 保留既有 kind | 原有 dispatch | 继续使用持久 outbox |

- 标题/预取/行动选项/记忆摘要不再创建新的进程内 `ThreadPoolExecutor`/daemon thread；
  旧 `clear()` 兼容 API 改为取消对应房间的 pending/processing 任务。
- 真实模型验收中发现并修复：行动选项 `action_option_max_tokens=240` 对带 reasoning
  的 `deepseek-flash` 会耗尽 completion 预算（finish_reason=length）导致 JSON 截断；
  默认提高到 1024，并在 `_generate_with_llm` 检测 `finish_reason=length` 记录
  `truncated` 元数据并显式抛错，不再静默返回空。
- `room_id` 透传：GameService 的开局/行动行动选项与预取改用可序列化 `generate_kwargs`
  入队；`AgentJobWorker._dispatch` 支持按 kind 执行新任务。

## 4. 自动测试

新增 `tests/test_agent_job_scheduling.py` 6 项：
1. 幂等入队（同 key 返回同任务）、kind 默认优先级、显式 priority 覆盖与高优先级先领、
   pending 取消不执行、结果持久化；
2. 失败重试（attempts/last_error/退避）到达 max_attempts 进入 failed 死信；
   processing 租约过期由新 worker 恢复并重试成功；已耗尽重试的超时任务标记 failed；
   processing 取消在回收时标记 cancelled 不重跑；
3. 两个 Worker 线程同时竞争一个 pending 任务，条件认领只派发一次且 attempts=1；
4. 标题 Agent：持久任务幂等入队、模拟 worker 崩溃（processing + 过期租约）、
   新 worker 恢复并真实写回标题，重复执行不重复写 `room.title.generated` 事件；
5. 行动选项与故事记忆摘要通过持久 Worker 执行：结果入 `result_json` 并复用，
   模型只调用一次；记忆摘要任务结果回读；
6. Agent 任务观测/取消 API（列表过滤、pending 取消、404）。

其他测试适配：标题/预取测试通过 `AgentJobWorker.run_once()` 驱动持久任务；
标题/预取/记忆缓存与既有 `clear()` 调用保持兼容；既有暗线/A2A/故事链路 worker 测试
全部回归通过。

门禁结果：
- 全量 MySQL 随机顺序 + 覆盖率门禁：**1191 passed / 行覆盖率 86.75%**；
- `scripts/layers.py check`：PASS（11 层 / 194 模块）；
- `dev_up.py` 重启后四进程 `/health` 均 200。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/agent_job_acceptance.py`；产物
  `data/golden/eval/agent_job_acceptance_20261230.json`：**passed=true**；
- 标题 Agent：持久任务入队后模拟旧进程崩溃（`processing` + 过期租约），
  新 `AgentJobWorker` 恢复重试（attempts=2）完成真实命名「退潮前的灯塔」，
  `room.title.generated` 事件仅 1 条，重复 `schedule` 返回 `scheduled=false`；
- 故事预取：60 分钟生成式房间 `set_ready` 入队 `story_prefetch`（payload 为可序列化
  `generate_kwargs`），新 Worker 真实分层生成写入 `result_json.story_data`；开局
  `prefetch_hit=true`、`story_stage=final`，重复调度幂等且该房间仅 1 个预取任务；
- 行动选项：真实 `start`/`act` 产生 2 个 `action_option_generate` 持久任务均
  `done`、`has_options=true`、`source=agent`，房间状态写入 `action_options`；
- 用量账本：共 17 条记录 / 210,318 tokens，purpose 覆盖 `title_agent`(1)、
  `action_option`(3)、`story_draft`(3)、`story_stage:*`、`gm:*` 等；
- 进程重启/中断恢复由持久任务租约恢复与跨 Worker 实例读取验证（同一真实房间任务
  在旧 worker 崩溃现场由新 worker 完成，无重复房间写入）。
