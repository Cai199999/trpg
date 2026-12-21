# 故事 Agent 拆分阶段 3 第二批验收（2026-12-21）

> 承接 `docs/memory/2026-12-17_followup_evolution_plan_v6_and_handoff.md` 优先级 1：
> 继续收敛 `GameService`，从“大编排类”拆出回合结算、引导协调与行动回合编排职责。

## 一、本次拆分

### 1. `TurnSettlementService`（`app/application/turn_settlement_service.py`）
- 回合快照捕获/恢复（`capture_snapshot` / `restore_snapshot`），保障无效回合完整回滚；
- 无效回合诊断记录（`append_invalid_turn_records`）与 LLM 错误归类/提示文案；
- 回合结算读模型：`turn_progress`、`extract_check_state`、`npc_trust_delta`；
- 诊断辅助：`routing_snapshot`、`effect_chain_from_tool_results`、`a2a_chain_from_tool_results`；
- 重复行动记忆：`previous_attempt` / `remember_attempt`；
- 卡关计时：`track_progress`。
- `GameService` 保留同名薄委托方法，兼容旧测试与调用方。

### 2. `GuidanceCoordinator`（`app/application/guidance_coordinator.py`）
- `maybe_offer_hint`：偏离主线/卡关提示判断、五级引导推进、`hint.offered`/`guide.exhausted` 事件发放；
- `guide_fields`：引导状态快照压缩；
- `refusal_replan`：明确拒绝时物化 recovery 节点、记录恢复代价与事件。
- `GameService._maybe_offer_hint` / `_guide_fields` / `_refusal_replan` 委托调用。

### 3. `ActionTurnService`（`app/application/action_turn_service.py`）
- 行动锁整体迁出：进程内锁、数据库租约、`_serialized_room_action` 装饰器；
  `game_service` 保留同名重导出，`tests/test_action_lock.py` 兼容；
- `execute_planned_tools`：规划工具延迟执行编排（普通工具 → 线索发放 → `resolve_node` 校验与回滚）；
- 叙事上下文组装辅助：`collect_new_items`、`ending_context`、`apply_hook_followups`、`apply_resolve_context` / `resolve_payload`。
- 构造时注入 `GameService` 既有能力（房间校验、行动者选择、规则解析、工具上下文、追踪、节点校验），行为保持不变。

### 4. 其他
- `app/application/platform_layers.py` 注册 3 个新模块到 L5；重新生成 `docs/architecture/`（150 模块 / 11 层 / PASS）；
- 新增真实验收脚本 `scripts/story_agent_stage3_acceptance.py`；
- 新增 Stage 3 服务委托与纯函数回归测试（`tests/test_story_host_services_stage3.py`）。

## 二、回归验证

- 全量测试：**951 passed**（`.venv/bin/pytest -q`，2:32）
- 分层检查：**PASS**（11 层 / 150 app 模块 / 0 未归属）
- 飞轮 CI：`scripts/flywheel_ci.py` 通过（旧基线仅实验元数据 warn）

## 三、真实模型验收（`deepseek-flash`）

产物：`data/golden/eval/story_agent_stage3_acceptance_20261221.json`
模型：`deepseek-flash`（`host_agent.v1`）

### 场景一：AI 主持新房间（CoC 第十三声钟，AI 主持）
- 新房间 `room_id=98`，开局叙事正常（钟楼、旅店老板、门板木茬），以问句收束；
- 玩家行动“检查钟楼入口的门锁和台阶灰尘”一回合：
  - 真实调用 `check.resolved=1`、`clue.discovered=1`、`node.resolved=1`，节点推进到 `kn_02b`；
  - GM 叙事兑现了检定与线索：鞋印只进不出、门锁锈死无新划痕、木茬从内侧翻卷、铁链垂向更低处；无无效回合；
  - 消息角色：`KP` / 玩家 / `系统`，`turn.invalid=0`。
- 结论：`passed=true`。

### 场景二：人类 KP + 2 玩家多人房间（CoC 黑鸦堡的雨夜）
- 新房间 `room_id=99`，KP 开局 + 两名玩家就绪/审批；
- 越序行动（玩家三抢先）返回 `NOT_YOUR_TURN` 并记录 `turn.violation=1`；
- 轮到玩家二行动，真实调用检定/线索，叙事描述停摆的旧钟、画像水汽与单程脚印，并以问句收束；
- 人类 KP AI 辅助 `gm_assist` 返回 `source=llm_kp_assist`（真实 LLM 顾问建议）；
- KP 密语只出现在玩家二视图，玩家三不可见；玩家二视图无 GM/DM 角色泄漏；
- 结论：`passed=true`。

总验收结果：`passed=true`。

## 四、后续

- v6 计划优先级 1 剩余：`start` 编排（SessionStartOrchestrator）与结局收束/拒绝分支进一步拆分（如确有必要）；
- 优先级 2：反馈目标 `agent:kp_agent` → `agent:host_agent` 迁移与拆分飞轮基线刷新；
- 优先级 3/4：CoC 模组扩充、共享 Redis 实连（需授权）。
