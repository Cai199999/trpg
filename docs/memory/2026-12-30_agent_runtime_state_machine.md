# P1-1 Agent Runtime 显式状态机/图编排抽离（2026-12-30）

> 对应演进计划 13.1 P1-1 / 13.2 第 3 项 / 14.7 第 3 项基础。目标：把行动回合的
> Agent 执行从 `GameService.act` 中的隐式流程抽成显式节点图
> `load_context → plan → tool_loop → validate → narrate → persist`，状态类型化并带版本，
> 支持 checkpoint、失败重试、取消、超时/中断恢复与只读重放；`GameService` 继续收敛为
> 用例门面，为 P1-2 工具权限、P1-3 Prompt/Context 版本与 P1-4 统一 Trace 打基础。

## 1. 状态机与领域模型（`app/domain/agent_runtime.py`）

- 协议版本：`schema_version = "agent_runtime.v1"`；每次状态转换 `state_version + 1`。
- 显式节点图（数据化 `RUNTIME_NODE_GRAPH`）：

  ```
  load_context -> plan -> tool_loop -> validate -> narrate -> persist
  ```

  - 后继由 `RUNTIME_NODE_GRAPH` 唯一约束；跳节点、倒序、重复完成、已完成后再转移
    均抛 `AgentRuntimeTransitionError`（`AGENT_RUN_INVALID_TRANSITION`，409）；
  - `persist` 为唯一终点，完成后 `status=completed`；拒绝/元规则/重复行动等提前收束走
    `short_circuit_state`：当前节点完成、后续节点标记 `skipped`，`outcome=short_circuit`；
  - `fail_node_state` 记录 `error`（code/message/error_kind/node/retryable/details），
    保留之前已完成节点与产物，供从失败节点重试；
  - `cancel_state` 生成 `AGENT_RUN_CANCELLED`；`interrupt_state` 用于崩溃/租约/超时回收，
    `status=interrupted` 且可恢复；
  - `retry_state` 支持从失败节点或更早节点重放（清空该节点及后续产物/完成记录，
    `attempt + 1`，写入 `retries`）；`resume_state` 仅允许 `interrupted`；
  - 状态是纯 JSON 可序列化结构，`validate_state` 校验 schema/状态/节点集合/字段类型，
    非法状态抛 `AgentRuntimeStateError`。

## 2. 持久化与执行服务（`app/application/agent_runtime_service.py`）

- 迁移 `0044_agent_runtime`：
  - `agent_run`：`room_id/turn_id/kind` 唯一标识一次 run；保存 `status`、`current_node`、
    `schema_version`、`state_version`、`checkpoint_seq`、`attempt`、`timeout_seconds`、
    `cancel_requested`、`lock_owner/locked_at`、`input_json/state_json/error_json/
    metrics_json`、`started_at/updated_at/finished_at`；
  - `agent_run_checkpoint`：`run_id + seq` 唯一，记录 `node/event/attempt/
    state_version/state_json/artifact_json/error_json`，是重放与恢复的审计真源。
- 乐观并发：每次节点转换用 `UPDATE ... WHERE id=? AND state_version=?`，`rowcount=0`
  抛 `AgentRuntimeConcurrencyError`（`AGENT_RUN_CONFLICT`，409），不会静默覆盖；
  并发测试中两个线程同时完成同一节点仅一个成功。
- 失败/取消/超时/恢复：
  - `guard(run_id, node)` 在节点边界检查取消标记与 `timeout_seconds`：
    `cancel_requested` -> 落 `cancelled` + checkpoint `run.cancelled`，
    超时 -> 落 `failed(timeout)` + checkpoint `run.timed_out`，然后在事务提交后抛
    `AgentRuntimeAborted`；调用方回滚本回合未完成副作用；
  - `recover_stale_runs(now, stale_seconds, room_id)` 把超过租约阈值仍 `running` 的
    run 回收为 `interrupted`（取消标记优先落 `cancelled`；超过 run 超时标 timeout），
    并可被 `resume_run`/`retry_run` 继续；
  - `retry_run` 允许 `failed/interrupted`（可指定 `from_node`），重置 `started_at`/
    `locked_at` 并刷新超时预算；
  - `replay_run` 只读返回 checkpoint 时间线、节点序列与校验结果（序号递增、版本不回退、
    最后 checkpoint 与 run 版本一致），不重复执行任何副作用。
- `ActionRuntimeHandle`：GameService 每回合句柄；`settings.agent_runtime_enabled=false`
  时全部钩子为无副作用空操作（保留旧执行路径对照/回退）。
- API（`app/api/routes.py`）：
  - `GET /api/v1/quality-platform/agent-runs`（房间/状态/kind 过滤）；
  - `GET /api/v1/quality-platform/agent-runs/{id}`（类型化状态 + checkpoint）；
  - `GET /api/v1/quality-platform/agent-runs/{id}/replay`（只读重放）；
  - `POST /api/v1/quality-platform/agent-runs/{id}/cancel|retry|resume`；
  - `POST /api/v1/quality-platform/agent-runs/recover`（回收超时/崩溃 run）。

## 3. GameService 收口与节点接线

- `GameService.act` 现在只是并发锁 + 用例门面：`_serialized_room_action` 后转交
  `_act_impl`；行动编排职责继续沿用已拆出的 `TurnOrchestrator`、`ContextService`、
  `ActionTurnService`、`NarrationService`、`TurnSettlementService`，新增
  `AgentRuntimeService` 负责显式状态机生命周期。
- 行动回合节点钩子：
  1. `load_context`：phase-1 短事务中写行动事件/场景/NPC 事件/钩子后果、组装规划上下文；
     进入前先 `recover_stale_runs(room_id=...)` 回收本房间遗留 run；拒绝/元规则/重复行动
     走 `short_circuit`；正常结束落 `load_context` 产物（场景/可见性/前节点/规则集/
     context 条目数）并进入 `plan`；
  2. `plan`：真实模型规划工具；规划失败落 `node.failed` 并走原无效回合回滚；成功记录
     意图/工具名/用量摘要；进入 `tool_loop`；
  3. `tool_loop`：工具执行、规划重试、离题分支、叙事前节点兜底；记录工具调用摘要
     （工具名/ok/错误/result key，不落敏感原值）、检定状态与自动结算标记；
  4. `validate`：组装叙事上下文、终局上下文、选择项与系统代价，记录 `check_state`、
     终局 id、缺失必需要素与上下文消息数；
  5. `narrate`：真实模型叙事（含流式/视角中间层）、后果审计与候选行动预热；成功记录
     叙事长度/hash/用量与计时；失败落 `node.failed`；
  6. `persist`：叙事校验/修订、时钟与状态写回、事件/埋点/调试快照、记忆更新；完成即
     run `completed`（checkpoint 共 7 条：`run.created` + 6 个 `node.completed`）。
- 可观测：调试快照 `extra.agent_runtime` 写入 `run_id/enabled/status/current_node/
  state_version/completed_nodes/checkpoint_seq`；失败/取消/超时回合在回滚快照后写
  `system.message(runtime_aborted=true)` 与 `turn.invalid(runtime_run_id/runtime_node)`；
  运行明细/checkpoint 同时可通过质量中台 API 查询。
- 取消/超时：`guard` 在 `plan/tool_loop/validate/narrate/persist` 入口检查；命中后
  `_runtime_aborted_response` 恢复回合快照（删除已写事件、恢复房间/角色/道具/场景状态），
  不推进剧情时间，再落取消/超时审计；run 保留最终状态与 checkpoint。
- 超时/租约配置：`AGENT_RUNTIME_ENABLED`（默认 true）、
  `AGENT_RUNTIME_TIMEOUT_SECONDS`（默认 120s）、`AGENT_RUNTIME_STALE_SECONDS`（默认 300s），
  用于单回合超时与崩溃遗留回收。

## 4. 重构说明与迁移边界

- **已抽离/收口**：节点图与合法转移（domain）、run/checkpoint 持久化、状态版本乐观锁、
  重放/重试/恢复/取消/超时回收、观测 API、调试快照摘要。
- **仍留在 `GameService._act_impl` 的部分**：各阶段具体业务逻辑（上下文构建、规划调用、
  工具执行、叙事校验、状态写回）。已按节点边界写入 checkpoint 并受状态机约束，但函数体
  仍较长；后续可在 P1-2/P1-4 稳定后继续迁入独立节点执行器/执行图，避免一次性搬迁
  1500 行引入回归。`start`、`answer_question` 等其他用例尚未接入节点图，暂保持原路径。
- **兼容与回退**：`AGENT_RUNTIME_ENABLED=false` 时不创建 run/checkpoint，行为与旧路径
  一致；默认开启。新表通过迁移 `0044` 建立，无历史数据回填需求。
- **中断恢复语义**：进程崩溃后遗留的 `running` run 会被下一次同房间行动自动回收为
  `interrupted`（可重放/恢复/重试），不会自动重放整回合副作用；取消/超时回合通过快照
  完整回滚。`retry_run`/`resume_run` 恢复的是状态机从指定节点继续的能力，节点执行器
  需保证自身幂等（当前行动的工具副作用在回合快照保护下由调用方决定是否重放）。

## 5. 自动测试

新增 `tests/test_agent_runtime.py` 11 项：
1. 状态机合法转移/非法转移（跳节点、倒序、重复完成、完成后转移、schema 校验）；
2. 失败重试、从更早节点重放、中断恢复、取消、短路（跳过后续节点）；
3. 服务持久化完整节点图 7 个 checkpoint、run 摘要与只读重放一致性；
4. 失败节点重试、短路重放、租约过期回收 -> resume -> 继续推进与重放；
5. 取消标记协作式取消（guard + checkpoint）、超时失败 + 重试刷新超时预算；
6. 两个线程并发完成同一节点的乐观锁冲突（仅一方成功、仅一条 node.completed）；
7. GameService 行动完整节点图、调试快照 `agent_runtime` 摘要、重放成功；
8. 规划失败：run 落 failed(plan) + node.failed，回合回滚无叙事；
9. 工具执行期间取消：run 落 cancelled(validate)、快照回滚、无行动/叙事残留；
10. 明确拒绝输入：短路 run（outcome=short_circuit、后续节点 skipped、重放一致）；
11. 质量中台 agent-runs 列表/详情/重放/取消/404 API。

门禁结果：
- 全量 MySQL 随机顺序 + 覆盖率门禁：**1202 passed / 行覆盖率 86.77%**
  （`--cov=app --cov-fail-under=85`，591.71s）；
- `scripts/layers.py check`：PASS（11 层 / 196 模块；新增 `app/domain/agent_runtime.py`
  与 `app/application/agent_runtime_service.py` 归属 L5）。

## 6. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/agent_runtime_acceptance.py`；产物
  `data/golden/eval/agent_runtime_acceptance_20261230.json`：**passed=true**。
- AI 主持房间（房间 1，`custom_d100` / `custom_lighthouse` / `lighthouse_30` 预设）：
  - 真实模型开局 + 6 轮行动：`kn_01 -> kn_02 -> kn_03 -> kn_04 -> kn_05`，
    终局 `ending_break_lens`，获取线索 3 个；第 2 轮为运行时关闭对照回合（不创建 run），
    其余 5 轮均生成并完成显式节点图 run（每条 run 7 个 checkpoint、完整 6 节点、
    `replay_ok=true`），调试快照含 `agent_runtime.run_id` 且记录真实工具调用；
  - 检定：`check.resolved` 事件均带 `state`；工具调用事件与快照 `tool_calls` 非空；
  - 恢复路径：真实房间内预置一条模拟崩溃遗留 `running` run，下一真实行动触发
    `recover_stale_runs` 自动回收为 `interrupted/AGENT_RUN_STALE`，随后通过
    `resume_run` 从 `load_context` 继续、`complete_node` 推进、`short_circuit` 收束，
    `replay_ok=true`（事件序列 `run.created -> run.interrupted -> run.resumed ->
    node.completed -> run.short_circuited`）；
  - 性能/延迟对照（同一房间真实模型回合，非严格同题 A/B）：运行时开启 5 轮平均
    11,270.5 ms（总相位 9,017.3 / 14,972.7 / 8,661.0 / 13,472.4 / 9,594.1 ms）；
    关闭对照回合 11,918.5 ms（`plan_ms=3,112.2`、`narrate_ms=5,625.8`、
    `total_ms=11,842.1`），未创建 run；checkpoint 持久化开销相对真实模型推理延迟为
    毫秒级，主要延迟仍来自规划/叙事推理。
- 人类 KP + AI 辅助房间（房间 2，`dm_mode=True`，人类 KP + 玩家）：
  - 真实模型开局 + 6 轮玩家行动到 `ending_break_lens`，线索 2 个；6 条行动 run 全部
    `completed`、完整节点图、7 checkpoint、`replay_ok=true`，快照/工具调用/检定正常；
  - 中断恢复路径同上验证通过；
  - `gm_assist` 返回真实模型 `source=llm_kp_assist`（3,344.2 ms，回复聚焦节奏与代价），
    KP 采纳发送 `gm_assist_send` 成功绑定 `assist_seq`。
- 验收检查项 28 项全部为 true（含两房间结局/检定/线索/工具/运行时/重放/恢复与
  AI 辅助真实模型检查）。

## 7. 后续约束

- P1-2 工具权限/插件化需要把 `tool_calls` 的 Policy Guard 元数据接入 `tool_loop`
  checkpoint 产物（当前仅落工具名/ok/错误/result keys 摘要）。
- P1-3 Prompt/Context 版本与契约需要把模板 hash/预算写入 `plan`/`narrate` 节点产物与
  调试快照。
- P1-4 统一 Trace 与成本预算可复用 `agent_run`/`agent_run_checkpoint` 作为 trace 骨架，
  并基于节点 metrics（`plan_ms/narrate_ms/total_ms/total_tokens`）做硬预算控制。
