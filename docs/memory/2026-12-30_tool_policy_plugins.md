# P1-2 工具注册插件化与统一权限元数据（2026-12-30）

> 对应演进计划 13.1 P1-2 / 13.2 第 3 项 / 14.7 第 3 项。目标：把工具权限语义从
> 各 handler 内的零散校验提升为集中数据表 + 统一 Policy Guard；处理器按领域拆成
> 插件 Mixin，缩减 `registry.py` 巨型文件；工具调用元数据进入 trace、调试快照、
> Agent Runtime `tool_loop` checkpoint 与质量中台观测。

## 1. 权限元数据数据表（`app/tools/policy.py`）

`TOOL_METADATA: dict[str, ToolMetadata]` 覆盖当前全部规则引擎的 48 个工具名
（custom_d100 v1/v2 13、coc7e 39、dnd5e_srd 15），字段：

| 字段 | 取值 | 用途 |
|---|---|---|
| `access` | `read` / `write` | 读/写语义，供审计与风险分级 |
| `idempotent` | bool | 同上下文中重复调用复用结果、不重复写副作用 |
| `risk_level` | `low` / `medium` / `high` / `critical` | 风险级别（高/关键写工具需确认） |
| `visibility` | `public` / `gm_only` / `internal` | 对调用 Agent 的可见性 |
| `allowed_agents` | host_agent / human_gm / kp_assist / ai_player / system | 允许调用的 Agent 身份 |
| `allowed_phases` | tool_loop / validate / auto / start / direct / gm_assist（按工具收敛） | 允许的 Runtime 节点/调用阶段 |
| `requires_confirmation` | bool | 是否要求确认（内部受信上下文或显式 `confirmed=true`） |

- 元数据缺失默认拒绝（白名单原则；不是硬编码业务分支，新增规则工具必须在数据表登记）；
- `build_tool_catalog / visible_tool_specs / visible_tool_names` 按调用 Agent 过滤可见
  工具并注入 `policy` 元数据：`ContextService` 的 LLM 工具目录与
  `ModeAgentConfig.describe()`（房间 agent_config）均返回带元数据的目录，`gm_only/internal`
  工具对 `ai_player` 不可见；
- 新增质量中台只读观测 API `GET /api/v1/quality-platform/tool-policy`：返回全部工具
  元数据表与已挂载插件摘要（`schema_version=tool_policy.v1`）。

## 2. 统一 Policy Guard（执行前统一裁决）

`ToolRegistry.execute` 在参数 schema 校验与 handler 调用之前统一执行：
1. 规则工具不存在 → 原有“当前规则不允许工具”；
2. `ToolPolicyGuard.evaluate(ctx, spec, args)`：
   - 元数据缺失 → `TOOL_POLICY_METADATA_MISSING`；
   - Agent 不在白名单：非 `public` 可见性 → `TOOL_NOT_VISIBLE`，否则
     `TOOL_AGENT_NOT_ALLOWED`；
   - `phase` 不在 `allowed_phases` → `TOOL_PHASE_NOT_ALLOWED`；
   - 需要确认且 `ctx.confirmation_confirmed == false` 且 `args.confirmed != true` →
     `TOOL_CONFIRMATION_REQUIRED`；
3. 参数 `jsonschema` 校验 → `TOOL_ARGS_INVALID`；
4. 幂等缓存（仅 `idempotent=true` 工具）：key 为显式 `idempotency_key` 或参数规范 JSON
   的 SHA-256；同 `GameContext` 重复调用返回缓存结果并标记 `idempotent_replay=true`，
   不重复执行 handler / 不重复写状态与事件；
5. handler 执行成功/失败结果统一附带 `policy` 元数据（allowed/code/message/tool/access/
   risk_level/visibility/allowed_agents/allowed_phases/requires_confirmation/confirmed/
   agent/phase），handler 内部业务校验继续保留。

`GameContext` 新增 `agent_id`（默认 `host_agent`）、`phase`（默认 `tool_loop`）、
`confirmation_confirmed`（默认 false）与 `idempotency_cache`；GameService
`_tool_context`、`_fork_actor_context` 与 NodeResolutionService 自动解析上下文标记为
内部受信调用（`host_agent` + `tool_loop`/`validate` + 已确认）；NodeResolution 自动结算
显式标注 `phase=validate`。`ActionTurnService` 按当前 ctx Agent 过滤允许工具目录，
未知/不可见工具走原有 `plan.unsupported_tool` 诊断。

可观测接线：
- `ActionTurnService._tool_summary` 保留 `policy/code/idempotent_replay`；
- `GameService._trace_tool_call` 的 `agent.tool_call` 事件记录 `policy/code/idempotent_replay`；
- 调试快照 `tool_calls` 携带 policy；
- Agent Runtime `tool_loop` checkpoint 产物记录每次调用的 `policy/code/idempotent_replay`；
- 自动节点兜底（early auto / offpath branch）的结果摘要同样透传 policy。

## 3. 处理器插件化与 registry 拆分

- 新增 `app/tools/plugins/`：
  - `combat.py`（`CombatToolPlugin`，18 个方法：CoC 战斗回合、攻击、急救、濒死、精神分析、
    神话知识等）；
  - `items.py`（`ItemClueToolPlugin`，17 个方法：线索发现/来源、钩子、结论、道具创建/
    发放/使用/分享等）；
  - `branching.py`（`BranchingToolPlugin`，7 个方法：动态分支、新链资格校验/预审、
    分支事实、`propose_story_chain` 等）；
  - `__init__.py`：`PLUGIN_MIXINS`、`PLUGIN_IDS`、`tool_plugin_summary()` 插件注册表。
- `ToolRegistry(CombatToolPlugin, ItemClueToolPlugin, BranchingToolPlugin)` 通过 Mixin
  挂载插件；核心基础工具（roll/check/move/ask/send/secret/resolve 等）与网关仍留在
  registry；`registry.py` 从拆分前 8035 行降至 4256 行（约 -47%），插件方法拆出 42 个；
- 插件类声明 `plugin_id / handler_keys / handler_methods`；`ToolRegistry.tool_plugins()`
  与 `/quality-platform/tool-policy` 可查询。
- 兼容性修复：`_ScriptedRng` 等测试/运行期骰子替换通过 `_dice_rng()` 延迟读取
  `app.tools.registry.DiceRng`，避免插件复制导入后丢失替换入口；直接调用
  `service.tools._handle_*` 的既有测试继续工作（Mixin 方法解析不变）。

## 4. 自动测试

新增 `tests/test_tool_policy_plugins.py` 7 项：
1. 所有规则集（custom v1/v2、coc7e、dnd5e）工具有元数据、元数据取值合法、host 目录
   完整、ai_player 过滤不可见工具、插件摘要与 `__module__` 验证插件挂载；
2. 质量中台 `GET /quality-platform/tool-policy` 返回元数据与插件；
3. `ai_player` 调用 `send_gm_note`（gm_only）被拒绝 `TOOL_NOT_VISIBLE`；
4. `phase=narrate` 调用 `resolve_node` 被拒绝 `TOOL_PHASE_NOT_ALLOWED`；
5. 未确认调用 `resolve_node` 被拒绝 `TOOL_CONFIRMATION_REQUIRED`，显式 `confirmed=true`
   可执行；未登记元数据工具被 `TOOL_POLICY_METADATA_MISSING` 拒绝；
6. `move_token` 同 key 重试复用结果且只产生 1 次移动事件；`update_character`（非幂等）
   重复调用真实扣血两次；
7. GameService 真实行动链路中 `agent.tool_call` trace、`TurnSnapshot.tool_calls` 与
   Agent Runtime `tool_loop` checkpoint 全部携带 allowed=true 的完整 policy 元数据。

回归：既有规则/工具/战斗/道具/分支/对局测试全部通过（含修复的 CoC 战斗 DiceRng 替换）。

门禁结果：
- 全量 MySQL 随机顺序 + 覆盖率门禁：**1214 passed / 行覆盖率 86.82%**
  （`--cov=app --cov-fail-under=85`，577.05s；含后台写放大保护 5 项测试）；
- `scripts/layers.py check`：PASS（11 层 / 200 模块；新增 `app/tools/policy.py`、
  `app/tools/plugins/*.py` 归属 L5）。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/tool_policy_acceptance.py`；产物
  `data/golden/eval/tool_policy_acceptance_20261230.json`：**passed=true（12 项检查）**。
- 真实新房间（custom_d100 / custom_lighthouse / lighthouse_30，房间 1）：
  - 开局 8,130.5 ms；行动「检查地下室铁门…」10,463.8 ms；
  - 真实模型工具调用 `check_skill`（risk=medium, visibility=public）与 `resolve_node`
    （risk=high, visibility=gm_only），二者 `ok=true` 且 policy `allowed=true`；
  - `agent.tool_call` trace、`TurnSnapshot.tool_calls`、Agent Runtime `tool_loop`
    checkpoint 全部包含完整 policy 元数据且 allowed=true；run `replay_ok=true`；
  - 同一真实房间上下文验证：`ai_player` 调用 `send_gm_note` → `TOOL_NOT_VISIBLE`；
    `phase=narrate` 调 `resolve_node` → `TOOL_PHASE_NOT_ALLOWED`；未确认调
    `resolve_node` → `TOOL_CONFIRMATION_REQUIRED`；重复 `roll_dice` 同幂等键 →
    `idempotent_replay=true` 且结果一致；
  - 插件摘要返回 combat/items/branching 及各自 `handler_keys`。

## 6. 迁移边界与后续

- 无数据库迁移；元数据表与 Policy Guard 为纯代码基础设施，兼容既有工具 Schema 与
  handler 业务校验；内部受信上下文默认确认，外部/未来 Agent 入口默认未确认（安全默认）。
- `registry.py` 仍保留核心工具与网关（约 4256 行）；后续可将核心 handler 与网关进一步
  按领域插件化，或把工具调用迁移到独立执行器；当前 P1-3/P1-4 可直接复用 policy 元数据
  做 Prompt 工具目录版本化与 Trace/预算归因。
