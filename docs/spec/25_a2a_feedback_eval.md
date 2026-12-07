# A2A 反馈与评测（设计草案）

> 版本：v0.1（2026-12-07）  
> 状态：**P0.2.1 / P0.2.2 / P0.2.3 已实现**（只读观测、反馈闭环、黄金集/回放/A-B）；真实 Agent 接入待后续  
> 定位：Agent 间调用（A2A）的请求/响应契约、反馈闭环与评测体系。  
> 相关：`04_roadmap_and_engineering.md`、`21_state_effects_ledger.md`、
> `24_coc_items_evolution.md`、`AGENT_REGISTRY.md`

## 0. 结论

A2A 的可靠性不能靠“调用成功”判断，必须靠三件事：

1. **契约**：每次调用都有明确的请求/响应 envelope、状态码与错误码；
2. **反馈**：失败、重试、拒绝、人工评价都作为一等事件记录；
3. **评测**：按 Agent、按任务、按链路分层量化，能回放、能对比、能回归。

先做只读观测与指标，再做反馈闭环；不要一开始就让 Agent 互相“自由评价”。

## 1. 现状（2026-12-07 核实）

| 能力 | 现状 |
| --- | --- |
| 持久化任务 | `AgentJob` outbox：`kind/payload/status/attempts/last_error/locked_by` |
| Worker | `AgentJobWorker`：claim、超时回收、最多 3 次重试 |
| 任务类型 | 目前只有 `secret_open` / `secret_reply` |
| Agent 登记 | `agent_registry.py`，含 GM / 角色 / 故事 / Item Agent（planned） |
| A2A 场景 | 角色创建 Agent 多轮；故事 Agent → Item Agent（待实现） |
| 观测 | 有 agent trace / turn snapshot，但没有统一 A2A request/response 事件 |
| 评测 | 有 E2E / 黄金集 / 风格指标；没有按 Agent 的成功率、重试率、交接质量 |

缺口：没有统一 trace、没有反馈事件、没有按 Agent 的评测口径。

## 2. A2A 契约

### 2.1 请求 envelope

```text
A2ARequest
  trace_id, request_id, parent_request_id?
  from_agent, to_agent
  task (story.item.create | character.review | ...)
  schema_version
  input: {...}
  deadline_ms?
  idempotency_key?
  created_at
```

### 2.2 响应 envelope

```text
A2AResponse
  trace_id, request_id
  status: ok | retryable | rejected | failed
  output?: {...}
  error_code?: string
  error_message?: string
  retry_after_ms?
  usage: {prompt_tokens, completion_tokens, latency_ms}
  validator: {ok, issues[]}?
  feedback?: {...}
```

状态语义：

- `ok`：通过 schema 与 validator，结果可用；
- `retryable`：调用方可以重试（超时、临时错误、schema 失败）；
- `rejected`：业务拒绝（权限、越界、可见性、规则不允许），不重试；
- `failed`：不可恢复错误，记录并交给人/诊断。

硬规则：

- 不允许静默回退到另一个 Agent 而不记录；
- 每次重试保留 `request_id` 与 `attempt`；
- 超时、重试上限、幂等键必须显式；
- 响应必须带 `usage`，成本可归属到 Agent 与任务。

## 3. 反馈闭环

### 3.1 反馈类型

| 类型 | 来源 | 例子 |
| --- | --- | --- |
| 隐式 | 调用方/系统 | 重试、拒绝、fallback、validator 失败 |
| 显式 | 调用方 Agent | 故事 Agent 反馈“道具不符合场景” |
| 人工 | GM/玩家/评审 | 抽样评分、标注错误类型 |
| 模型 | 独立 check model | 语义一致性、越界检查 |

### 3.2 反馈事件

```text
a2a.requested
a2a.responded
a2a.retried
a2a.rejected
a2a.failed
a2a.feedback
```

`a2a.feedback` payload：

```text
{
  trace_id, request_id, from_agent, to_agent,
  verdict: accept | revise | reject,
  reason_code: out_of_scene | stat_mismatch | leak | schema | other,
  reason_text,
  suggested_fix?,
  source: caller | human | check_model,
  created_at
}
```

边界：

- 模型反馈只作建议，不直接改状态；
- 人工反馈优先于模型反馈；
- 反馈必须能追溯到具体请求与输出。

## 4. 评测体系

### 4.1 分层

| 层 | 评什么 | 例子 |
| --- | --- | --- |
| 单元 | schema、权限、可见性、数值白名单 | Item Agent 输出是否合法 |
| 任务 | 单个 Agent 是否完成任务 | 道具是否创建成功、是否符合场景 |
| 交接 | A2A 前后是否一致 | 故事 Agent 收到道具后是否接受 |
| 端到端 | 玩家体验与状态正确性 | 道具使用后状态、叙事、回滚一致 |

### 4.2 指标

| 指标 | 定义 | 用途 |
| --- | --- | --- |
| 任务成功率 | `ok / all` | Agent 基本可用性 |
| 首次通过率 | 第一次响应 `ok` 的比例 | 减少重试与成本 |
| 重试率 | `retried / all` | 契约或模型稳定性 |
| 拒绝原因分布 | 按 `reason_code` 统计 | 定位规则/提示词问题 |
| 交接接受率 | 调用方 `accept / all feedback` | A2A 协作质量 |
| P50/P95 延迟 | 按任务与 Agent | 体验与超时设置 |
| 单任务 token/成本 | usage 汇总 | 预算与模型选型 |
| 状态一致率 | 账本回放 == 实际状态 | 防止 A2A 改坏状态 |
| 泄露率 | 敏感信息进入错误 Agent/频道 | 安全 |
| 人工评分 | 抽样 rubric | 质量兜底 |

### 4.3 黄金集与回放

- 为每个 A2A 任务建固定输入集（正常、边界、越界、注入）；
- 记录请求、响应、validator、feedback、usage；
- 回放使用同一 seed/model/prompt 版本，比较结果与指标；
- A/B：模型、提示词、模板、retry 策略；
- 回归门槛：成功率、首次通过率、状态一致率不得下降。

### 4.4 在线抽样

- 默认抽样 5%–10%，高风险任务（关键道具、永久特质、结局）100%；
- 人工 rubric：正确性、场景一致性、可见性、可玩性；
- 第二模型语义审核只作辅助，成本独立记录；
- 反馈进入 `a2a.feedback`，不直接改状态。

## 5. 调试与快照

`TurnSnapshot` / agent trace 增加 `a2a_chain`：

```text
[{
  trace_id, request_id, from_agent, to_agent, task,
  request, response_status, error_code,
  validator, retry_count, feedback, usage
}]
```

要求：

- 能按 `turn_id` 串起一轮内所有 A2A；
- 能按 `trace_id` 串起跨轮任务；
- 失败、重试、拒绝都要有记录；
- 敏感输入按频道/可见性裁剪。

## 6. 版本顺序

### P0.2.1 只读观测（先做）

- A2A request/response 事件；
- `a2a_chain` 进入快照；
- 按 Agent/任务统计成功率、重试率、延迟、token；
- 不做自动反馈，不改调用逻辑。

### P0.2.2 反馈闭环

- 调用方 feedback（accept/revise/reject + reason_code）；
- 重试/拒绝/fallback 自动写 feedback；
- 人工抽样入口（先 CLI/接口，后 UI）；
- 反馈驱动提示词/模板调整，保留变更记录。

### P0.2.3 评测与路由

- 黄金集与回放；
- A/B 模型/提示词/模板；
- 按任务路由到不同模型；
- 成本与质量看板。

## 7. 验收

| 用例 | 期望 |
| --- | --- |
| 成功调用 | `a2a.requested` + `a2a.responded(ok)` + usage |
| Schema 失败 | `retryable`，重试计数 +1，不静默回退 |
| 业务拒绝 | `rejected`，error_code 明确，不重试 |
| 超时 | `retryable`，按策略重试，最终 failed 可查 |
| 调用方不满意 | `a2a.feedback(revise/reject)` 可追溯 |
| 人工抽样 | 反馈写入，关联 trace/request |
| 回放 | 同输入/seed/model 版本结果可比较 |
| 状态一致 | A2A 引起的状态变更可通过账本回放验证 |

### 7.1 P0.2.1 实现（2026-12-07）

| 能力 | 位置 |
| --- | --- |
| `a2a.requested / responded / retried` 事件 | `app/application/agent_job_service.py` |
| 事件进入 agent trace | `GameRepository.list_agent_trace` |
| 指标汇总 | `app/application/a2a_metrics.py` |
| `GET /rooms/{id}/a2a-metrics` | `app/api/routes.py`、`GameService.get_a2a_metrics` |
| 同步 A2A 链 | `TurnSnapshot.a2a_chain` |
| 测试 | `tests/test_a2a_metrics.py` |

指标已包含：请求数、响应数、重试数/重试率、成功率、按
`from_agent -> to_agent:task` 分组的 ok/retryable/rejected/failed、
P50/P95 延迟、prompt/completion token。

已知限制：

- 暂未新增 `trace_id/request_id` 数据库列，使用 `room:id:job:id` 派生；
- `secret_open/reply` 暂未回传 usage，token 先记 0；
- 异步任务不嵌入单回合快照，通过 `a2a.*` 事件与指标接口查看；
- 多 worker 同时追加事件时的房间 seq 竞争留给 P0.2.2 处理。

### 7.2 P0.2.2 实现（2026-12-07）

| 能力 | 位置 |
| --- | --- |
| `a2a.feedback` 事件与校验 | `app/application/a2a_feedback_service.py` |
| `POST /rooms/{id}/a2a-feedback` | `app/api/routes.py`、`GameService.record_a2a_feedback` |
| 系统自动反馈 | `AgentJobWorker`：retryable → revise，failed → reject |
| 指标扩展 | `A2AMetricsService`：feedback total/accept/revise/reject、acceptance_rate、by_reason、分组反馈计数 |
| 测试 | `tests/test_a2a_metrics.py` |

边界：

- 反馈只写事件，不直接改状态；
- `verdict` 只允许 accept / revise / reject；
- `source` 只允许 caller / human / check_model / system；
- 人工反馈优先于模型反馈；模型反馈只作建议。

尚未做：

- Web UI 抽样评审界面（当前用 API/CLI）；
- 反馈自动改提示词/模板（先人工迭代，保留变更记录）；
- 反馈前校验 `request_id` 是否存在；
- P0.2.3 的黄金集、回放与 A/B。

### 7.3 P0.2.3 实现（2026-12-07）

| 能力 | 位置 |
| --- | --- |
| 黄金集加载（JSON/JSONL） | `app/application/a2a_eval_service.py` |
| 回放与断言 | `A2AEvalService.run`：status / error_code / validator / output_contains |
| A/B 对比 | `A2AEvalService.compare`：pass_rate delta + 回归门槛 |
| CLI | `scripts/a2a_eval.py` |
| 示例黄金集 | `data/a2a/golden/cases.json`（normal/schema/boundary/injection） |
| 测试 | `tests/test_a2a_eval.py` |

回归门槛：

- `--min-pass-rate`：候选整体通过率下限；
- `--max-drop`：相对基线允许的最大跌幅；
- 任一不满足即 `regression=true`，CLI 退出码 1。

真实接入（2026-12-07）：

- `app/application/item_agent_service.py` 提供最小 Item Agent；
- executor：`app.application.item_agent_service:item_agent_executor`；
- 有真实模型时走独立 `item_agent_model`（空则回退主模型）；
- 无模型/失败时走确定性模板；
- 校验：session 道具次数必须是 >=1 整数、关键道具必须绑定节点/线索且
  `effects` 为空、effects 必须是结构化对象、注入/泄密直接 reject；
- 真实 LLM 跑黄金集：4/4 通过（正常、schema、越界、注入）。

当前限制：

- Item Agent 目前只生成道具模板，不写容器、不应用效果；
  容器写入与效果账本仍待 3A/3B；
- 黄金集期望值是候选契约，后续按真实 Agent 校准；
- 还没有模型/提示词路由的自动 A/B，只提供对比函数与门槛。

## 8. 待决策

- 第一批接入哪些 A2A：故事→Item、故事→角色、GM→诊断？
- 人工抽样比例与 rubric；
- 是否启用独立 check model 做语义反馈；
- trace/request 保留周期；
- 反馈是否影响 Agent 的提示词自动更新，还是只做人工迭代；
- 多 Agent 并发时的 trace 合并与顺序。

## 9. 一句话总结

A2A 的“反馈”不是一句“收到”，而是可追溯的 verdict；
A2A 的“评测”不是一次跑通，而是可回放、可对比、可回归的指标。
先把请求/响应/反馈变成事件，再把指标变成门槛，最后才让 Agent 互相改进。
