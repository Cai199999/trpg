# P2-1 多 Agent 协作运行时（2026-12-30）

> 对应演进计划 13.1 P2-1 / 13.2 第 4 项。目标：定义 A2A 消息 schema/版本、
> 角色单写者与只读观察者边界、统一上下文投影协议、Agent 任务优先级与循环/死锁/
> 超时保护，并把协作调用审计接入既有事件/Trace/用量体系。

## 1. 协作领域契约（`app/domain/agent_collaboration.py`）

- 版本：`A2A_MESSAGE_SCHEMA_VERSION="a2a.message.v2"`、
  `COLLABORATION_PROTOCOL_VERSION="agent_collaboration.v1"`、
  `CONTEXT_PROJECTION_PROTOCOL_VERSION="agent_context_projection.v1"`。
- `AgentMessage`（v2）字段：`schema_version / message_id / trace_id / request_id /
  from_agent / to_agent / task / payload / visibility / priority / hop_count /
  max_hops / deadline_ms / mutates_state / read_only / parent_message_id /
  created_at`；`to_dict/from_dict/validate` 校验必填字段、schema 版本、visibility
  枚举、hop 越界与 deadline；`new_message` 自动生成 message/request id 并按
  `agent_task_priority(to_agent, task)` 填优先级、按角色派生 `read_only`。
- 角色边界数据表 `ROLE_POLICIES`：
  - 唯一状态写者：`host_agent`（`state_writer=True, read_only=False, can_call_tools=True`，
    允许 gm/table/player_self/system 可见性）；
  - 只读观察者：`kp_assist`（gm/table）、`ai_director`（table）、`ai_player_agent`
    （table）、`character_agent`（character）、`item_agent`（gm/table）、
    `action_option_agent`（table）、`secret_agent`（player_self/gm）、
    `branch_agent`（gm/table）、`story_agent`（gm/table/character）；未登记 Agent
    默认最小权限只读 + table；
  - 别名映射（`gm.coc`/`ai_player`/`gm.assist`/`character` 等）统一归一。
- 任务优先级数据表 `TASK_PRIORITIES`：`host.turn/start/plan/narrate=10`、
  `kp.assist=20`、`ai.director=25`、`ai.player.*`/`character.chat=30`、
  `item.create=40`、`action.options=45`、`secret.open=50`、`secret.reply=55`、
  `branch.plan=60`、`story.draft/prefetch=70`；数值小优先，与 AgentJob 调度同向。
- 统一上下文投影 `project_context_for_agent(agent_id, context, visibility, play_mode,
  story_injection, hidden_terms)`：
  - 请求超角色 `allowed_visibilities` 直接 `A2A_VISIBILITY_DENIED`（403）；
  - host/kp_assist 等 GM 侧可读 GM/table 视图（仍经 `compact_user_context` +
    `prepare_llm_user_context`，遵守 play_mode 隐藏字段与前序 P1-3 契约）；
  - `ai_player_agent` 仅 table 公共字段白名单：递归剥离 `gm_truth / secret /
    secret_line / hidden_identity / knowledge_tiers / hook_* / story_bible / keeper /
    character_ledger/world_ledger` 等敏感键，并清 `state/world` 中内部字段；
  - `character_agent` 仅 `character/draft/messages/form/requirements...` 白名单；
  - 其他只读观察者仅保留非敏感公共键；`projection_metadata` 输出协议/角色/可见性/
    读写/工具权限元数据。
- `A2ALoopGuard`（进程内线程安全）：
  - 同 trace 检测调用环（A→B 活跃时 B→A 拒绝）、调用链深度上限、最大 hop 数；
  - 同一 request_id 重入判定死锁 `A2A_DEADLOCK_DETECTED`；
  - deadline / 默认超时判定 `A2A_TIMEOUT`；
  - 不同 trace 并发互不阻塞；`run(message, fn)` 返回结果与调用深度。
- `collaboration_policy_payload()` 输出协议版本、消息 schema、角色表、优先级表、
  单写者列表与循环保护参数。

## 2. 协作运行时服务（`app/application/agent_collaboration_service.py`）

- `AgentCollaborationService.execute(message, executor, room_id=..., ...)`：
  1. 校验 v2 消息契约；
  2. 角色边界：`mutates_state=True` 且目标角色非 `state_writer` →
     `A2A_PERMISSION_DENIED`（403，不调用 executor）；visibility 越权 →
     `A2A_VISIBILITY_DENIED`；
  3. 生成投影消息交给 executor（原消息不改，executor 只见投影后 payload）；
  4. `trace_scope(trace_id/request_id/room_id, source=a2a:task)` 内通过
     `A2ALoopGuard` 执行；成功/失败均落 `a2a.requested` / `a2a.responded` 事件
     （schema/protocol/projection 版本、trace/priority/hop/depth/read_only/
     state_writer/mutates_state/input/output/usage/latency）；
  5. 支持并发协作文档/多消息 `execute_chain` 与 `policy_snapshot`。
- `agent_job_service.a2a_identity` 同步增加 `schema_version / protocol_version /
  hop_count / read_only`（既有 A2A identity 字段保持兼容）。
- 质量中台 API：`GET /api/v1/quality-platform/collaboration-policy` 返回协作契约、
  角色边界、优先级与循环保护配置。

## 3. 自动测试

新增 `tests/test_agent_collaboration.py` 6 项：
1. a2a.message.v2 序列化/反序列化/必填字段/非法可见性/非法 schema/跳数越界校验；
2. 角色策略单写者/只读观察者/别名/任务优先级顺序与 policy payload；
3. 上下文投影隔离：host/kp 可读 GM 视图与 hidden_terms 清理；ai_player 剥离
   gm_truth/secret/角色私有字段/钩子，请求 gm 可见性被拒绝；character_agent
   白名单不含 gm/party/story_bible；
4. `A2ALoopGuard` 环检测、同 request 死锁、最大跳数、deadline 超时、不同 trace
   并发通过且 active_count 归零；
5. 协作服务：只读 Agent 投影 + 写边界拒绝 + host 写者允许 + 越权 visibility 拒绝 +
   a2a.requested/responded 事件契约（schema/protocol/trace/priority/read_only）；
6. 3 线程并发协作全部成功且事件 trace 对应 + collaboration-policy API。

回归：既有 A2A 指标/反馈、Agent Registry、AI Player、KP Assist、角色 Agent 流式与
Trace/Budget 测试全部通过。

门禁结果：
- 全量 MySQL 随机顺序 + 覆盖率门禁：**1234 passed / 行覆盖率 86.95%**
  （`--cov=app --cov-fail-under=85`，576.95s）；
- `scripts/layers.py check`：PASS（11 层 / 208 模块；新增
  `app/domain/agent_collaboration.py`、`app/application/agent_collaboration_service.py`
  归属 L5）。

## 4. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/agent_collaboration_acceptance.py`；产物
  `data/golden/eval/agent_collaboration_acceptance_20261230.json`：
  **passed=true（10 项检查）**。
- 四类 Agent 协作场景各 1 局（全部经 `AgentCollaborationService` 执行并落
  a2a.message.v2 事件）：
  - **host_agent（唯一写者）**：custom_lighthouse 预设新房间真实行动（plan/narrate），
    状态写者投影 `state_writer=true`/`read_only=false`/priority=10，payload 中的
    `gm_truth` 仅主持可见，a2a.requested/responded 事件 schema/protocol 校验通过；
  - **kp_assist（只读 GM 视图）**：dm 模式新房间真实 `gm_assist` 返回
    `source=llm_kp_assist` 可执行建议，`read_only=true`/priority=20，
    契约事件 2 条；
  - **ai_player_agent（只读公开视图）**：真实房间 AI 玩家提议 `status=proposed`，
    投影后 payload 仅 `character/public_snapshot`，GM 真相与 `secret_line` 均被剥离，
    `read_only=true`/priority=30；
  - **character_agent（只读角色视图）**：真实角色 Agent 对话返回
    `source=model` 角色建议，投影 payload 仅 `messages`（无 gm_truth），事件契约通过。
- 防护验收：嵌套 A→B→A 调用被 `A2A_LOOP_DETECTED` 拦截；只读 Agent
  `mutates_state=True` 被 `A2A_PERMISSION_DENIED` 拦截；ai_player 请求 gm 可见性被
  `A2A_VISIBILITY_DENIED` 拦截；3 线程并发协作全部成功且 active_count=0。
- 文档：本文件。

## 5. 边界与后续

- 协作运行时是平台内的薄协调层：业务状态/工具/可见性仍由 host 写者与平台事务
  控制，A2A 消息只承载结构化请求与结果；循环保护当前为进程内（单进程/同 trace），
  多实例共享需要 Redis/DB 租约（P2-3 后续）。
- P2-2 LLMOps 可复用 a2a 事件契约、Trace/预算与协作优先级做评测/告警；
  现有各业务 Agent 内部提示仍可继续按需接入统一投影协议的细化角色视图。
