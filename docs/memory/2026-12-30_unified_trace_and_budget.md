# P1-4 统一 Trace 与 LLM 成本/预算硬控制（2026-12-30）

> 对应演进计划 13.1 P1-4 / 13.2 第 3 项。目标：`trace_id` 贯穿 API→动作锁→
> Agent Runtime→工具→LLM→事件/快照→RAG 日志→持久任务/A2A；按房间/Agent/用户/
> 时间窗配置 token 与成本预算，支持超限降级/拒绝/告警；质量中台可查询统一 trace
> 与成本/预算趋势。

## 1. 统一 Trace 上下文（`app/domain/trace.py`）

- `TraceContext(trace_id, request_id, room_id, turn_id, profile_id, source)` 基于
  ContextVar 保存；`new_trace_id(prefix)` / `normalize_trace_id` 生成/校验（最长 80，
  非法字符替换为服务端生成）；`trace_scope(...)` 建立并在退出时恢复外层上下文；
  `update_trace_context(...)` 在回合/成员确定后补充 room/turn/profile；
  `run_with_trace_snapshot(context, fn, ...)` 用于线程池显式传入父线程 Trace 快照。
- 入口与传播：
  - `ActionRequest.trace_id` 可选；`GameService.act` 包装 `trace_scope` 并传给
    `_act_impl`，生成 `turn_id` 后补充 turn/profile；`start` 同样包装 trace_scope；
  - Agent Runtime `agent_run.state_json`/`input_json` 增加 `trace_id`，checkpoint 状态快照
    携带；
  - `GameContext.trace_id` + `_tool_context` 默认 `current_trace_id()`；工具 item A2A
    身份优先使用当前 trace；
  - `GameRepository.append_event` 在 Trace 上下文内自动为 payload 补 `trace_id`/`turn_id`
    （不覆盖调用方显式值），事件含 action/narrative/tool/turn.invalid/budget alert 等；
  - `DebugSnapshotService.record` payload 写入 `trace_id`；`ContextService.build`
    默认 `trace_id=current_trace_id()` 传入 `RagRetrievalLog.trace_id`；
  - `llm_usage_service.record_llm_usage` 自动把当前 `trace_id`/`turn_id`、room_id/profile_id
    从 Trace 上下文兜底写入 `llm_usage_record`（列与 metadata）；
  - `agent_job_service.enqueue` 自动把当前 `trace_id` 写入 payload；`AgentJobWorker`
    执行 `_dispatch` 时用 `trace_scope(trace_id=identity.trace_id, ...)` 包裹；A2A identity/
    事件沿用 payload trace_id；
  - `GameService.act` 中世界变化审计/行动选项的 ThreadPoolExecutor 用
    `run_with_trace_snapshot` 复制 Trace 上下文。

## 2. LLM 成本/预算策略与硬控制

- 迁移 `0045_llm_budget_policy` 新增两张表：
  - `llm_budget_policy`：`scope_type(global/room/agent/user)` + `scope_id` + `window(turn/hour/day)`
    唯一；`max_tokens` / `max_cost_usd` / `enforcement(warn/degrade/reject)` /
    `degrade_max_tokens` / `enabled` / `note`；
  - `llm_budget_alert`：预算命中独立告警表（房间事件在无效回合回滚时会被删除，
    独立表保证告警不丢失），含 policy/room/trace/turn/action/enforcement/scope/
    spent/max/agent/phase/model/requested/effective tokens/payload。
- `app/domain/llm_budget.py`：纯策略评估 `evaluate_budget`，按严格程度
  reject > degrade > warn 合并；degrade 将 `effective_max_tokens` 收紧到策略上限；
  reject 设 effective=0、allowed=false；`LlmBudgetExceeded`（`LLM_BUDGET_EXCEEDED`，429）。
- `app/application/budget_service.py`：
  - 策略 CRUD + 参数校验（非法 scope/window/enforcement、非 global 缺 scope_id、
    额度全 0 拒绝）；
  - `spent_for_policy` 从 `llm_usage_record` 聚合窗口消耗：turn 依据 metadata.turn_id，
    hour/day 按 created_at 截断；按 scope 过滤 room_id/profile_id/metadata.agent/
    global；
  - `evaluate_llm_budget/enforce_llm_budget`：匹配启用策略 → 聚合消耗 → 裁决 →
    写 `llm_budget_alert`（并按策略+窗口+turn 去重节流）+ 房间 DM 审计事件
    `llm.budget_alert`；
  - `budget_cost_trends(days, room_id)`：按日 records/tokens/cost、budget warn/degrade/
    reject 计数，按 agent/model 汇总 token/cost，最近告警与策略列表。
- LLM 接入：
  - `OpenAICompatibleClient.respond/respond_stream` 在 HTTP 请求前调用预算门禁：
    reject 直接抛 `LlmBudgetExceeded`（不发请求、不产生 token/用量），degrade 降低
    `max_tokens` 并允许执行，warn 放行并告警；预算命中写入 Prompt 审计 metadata
    `budget_action/budget_hits`；`TurnSettlementService.llm_error_kind` 新增 `budget`
    分类与可读提示（无效回合回滚，不推进剧情时间）；
  - `StoryStageLLM._call_http`、`StoryGeneratorService._draft_with_llm` 同样接入预算门禁。
- 质量中台 API：
  - `GET/POST /api/v1/quality-platform/budget-policies`、
    `DELETE /quality-platform/budget-policies/{id}`；
  - `GET /api/v1/quality-platform/cost-budget?days=&room_id=`（成本/预算趋势）；
  - `GET /api/v1/quality-platform/traces?room_id=&trace_id=`：聚合事件（含 a2a.*）、
    LLM 用量、Agent Runtime run、调试快照、RAG 日志、AgentJob/A2A、预算告警，返回
    counts/total_tokens/cost/linked 与明细。

## 3. 自动测试

新增 `tests/test_trace_budget.py` 7 项：
1. Trace 生成/校验/嵌套 scope/退出恢复；
2. 纯预算评估：allow/warn/degrade/reject 优先级、degrade 收紧、reject 拒绝；
3. 预算服务 turn 窗口 degrade→reject 命中：告警写入独立表+事件、trace/turn 关联、
   trace_summary 聚合 budget_alerts；
4. OpenAI 客户端：degrade 实际把 HTTP `max_tokens` 降为 64 且 meta.prompt_audit
   记录 budget_action；reject 在 HTTP 请求前抛错（captured 不增加）；
5. GameService.act 指定 trace_id：事件（action/narrative）、TurnSnapshot、AgentRun
   state/input、trace API 全链路一致；
6. 预算策略 API CRUD + 校验 + cost-budget 趋势（daily/by_agent/by_model/budget_alerts）；
7. Trace 传播到 AgentJob payload/A2A identity/Trace 聚合与线程池快照任务。

回归：既有对局/Agent Runtime/Prompt/工具/AgentJob 等测试套件均通过。

门禁结果：
- 全量 MySQL 随机顺序 + 覆盖率门禁：**1228 passed / 行覆盖率 86.93%**
  （`--cov=app --cov-fail-under=85`，562.95s）；
- `scripts/layers.py check`：PASS（11 层 / 206 模块；新增 `app/domain/trace.py`、
  `app/domain/llm_budget.py`、`app/application/budget_service.py`、
  `app/application/trace_service.py` 归属 L5）。

## 4. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/trace_budget_acceptance.py`；产物
  `data/golden/eval/trace_budget_acceptance_20261230.json`：**passed=true（9 项检查）**。
- 真实新房间（custom_d100 / lighthouse_30）：
  - turn 窗口 `warn` 预算策略（max_tokens=1）：真实 action（plan/narrate）正常完成，
    行动回合内 narrate 调用前命中 warn 并放行；trace `accept-trace-ok` 聚合事件 9、
    LLM 调用 3（均带 prompt_hash/template/agent/phase/budget 与 trace_id）、AgentRun 1、
    快照 1、RAG 日志 2、预算告警 1；事件/快照/Runtime state/input/usage/RAG 全部
    trace_id 关联；
  - room day 窗口 `reject` 策略（max_tokens=1）：下一次真实 action 在发起 LLM 前被
    硬拒绝（`LlmBudgetExceeded` 被降级为 invalid turn），房间状态回滚、不新增
    llm_usage_record（before=after=4），trace `accept-trace-reject` 仍可关联
    `llm.fallback/turn.invalid/system.message`、failed AgentRun 与 reject 预算告警；
  - 成本/预算趋势：当日 4 条用量、27,059 tokens、$0.007662，预算告警 2 条
    （warn 1 / reject 1），`by_agent=host_agent`、`by_model=deepseek-flash`，
    策略列表含 reject；质量中台 `/traces`、`/cost-budget`、`/budget-policies` 可查询。
- 文档：本文件。

## 5. 边界与后续

- 预算窗口消耗为实时查询 `llm_usage_record`（最多 5000 条），适合当前规模；更大规模可
  增加按 scope/window 的聚合缓存表；
- 预算告警独立表 + DM 事件双写，避免回滚丢失且可在房间审计/质量中台追溯；
- P2-1 多 Agent 协作、P2-2 LLMOps 可复用 `trace_id`、预算策略与成本趋势；
  `quality_platform.html` 当前通过质量中台 API 查询，页面成本/预算面板可按需补充。
