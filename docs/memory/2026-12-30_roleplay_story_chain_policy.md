# 14.10 饰演模式新链生成策略与临时发散边界（2026-12-30）

> 对应演进计划 14.10。目标：饰演模式默认/策略关闭持久新链与新结局，仅保留临时发散
> `return`（回到原主线与既有结局）；调查模式保持新链生成能力；拆分临时分支与持久新链
> 开关并暴露设置/视图/双前端禁用原因；未来饰演实验新链必须另开实验开关并通过角色
> 钩子一致性门禁。

## 1. 领域策略（`app/domain/story_chain.py`）

- 新增设置键 `temporary_branch_enabled` 与策略函数 `story_chain_policy(room_or_state)`：
  - **预设故事**：持久新链默认关闭（保留显式设置开关兼容）；
  - **生成式调查模式**：持久新链默认开启，房间设置可开关；
  - **生成式饰演模式**：持久新链策略关闭，`story_chain_can_enable=false`，
    常规设置禁止开启，错误码/原因 `STORY_CHAIN_DISABLED_FOR_PLAY_MODE`；
    仅全局实验开关 `STORY_CHAIN_ROLEPLAY_EXPERIMENT_ENABLED`（默认 false）启用时
    才允许显式开启，并附带实验风险提示；
  - **临时发散** `temporary_branch_enabled` 默认 true，可由房间设置关闭；同时受全局
    `story_dynamic_branch_enabled` 约束；返回 `temporary_branch_allowed` 与禁用原因。
- 新增 `temporary_branch_enabled(room_or_state)`；`story_chain_enabled` 改为玩法模式感知。
- `app/config.py` 新增 `story_chain_roleplay_experiment_enabled: bool = False`。

## 2. 门禁与临时分支边界

- **游戏服务门禁**（`GameService`）：
  - `start_fork_branch`、`generate_story_chain_job`、`end_fork_branch` 统一按策略校验，
    饰演模式返回 `STORY_CHAIN_DISABLED_FOR_PLAY_MODE`（409）；
  - `room_settings` / `update_room_settings` 暴露并校验 `story_chain_enabled`、
    `temporary_branch_enabled`、`story_chain_can_enable`、`story_chain_disabled_code/reason`、
    `roleplay_experiment_enabled/warning`、`temporary_branch_allowed/disabled_reason`；
    饰演模式尝试开启持久新链直接 409，保留关闭与临时分支切换；
  - `_maybe_enter_offpath_branch` 在 `temporary_branch_enabled=false` 时不创建临时分支；
  - `_build_view` 在 `state` 暴露同套策略字段（含禁用原因），供双前端禁用入口。
- **工具层**（`app/tools/registry.py`）：
  - `propose_story_chain`、`_materialize_dynamic_branch` 按策略拦截持久新链/新结局与
    临时分支禁用；
  - **临时发散（return）状态恢复** `app/domain/dynamic_branch.py`：
    - `snapshot_temp_branch_state` 在临时分支入口（节点结算副作用/钩子触发前）记录
      正史状态快照；`restore_temp_branch_state` 在返回主线/回滚时恢复
      `clues/conclusions/flags/hook_status/hook_resolutions/hook_events_fired/
      hook_pending/hook_meta/ending_id/ending/ending_epilogue/resolved_nodes/
      node_beats/failed_nodes/node_outcomes/world_clock_min/clock_min/case_facts`，
      并移除该分支的临时动态节点/边与 `dynamic_nodes_created`；分支历史摘要保留在
      `dynamic_branch.history` 与 `story.branch.exited` 事件；
    - 临时分支期间 `hook_action` 被拦截（`TEMPORARY_BRANCH_HOOK_BLOCKED`），
      不结算/改写角色钩子 flags；临时分支不会写入 branch_facts / 新主线归档；
  - `_materialize_dynamic_branch` 对「饰演实验新链」传入
    `require_hook_contract=True`，生成候选必须通过钩子一致性门禁；新主线结局落库前
    `_prevalidate_new_mainline_ending` 同样接入钩子门禁。
- **角色钩子一致性门禁**（`app/application/story_chain_quality_service.py`）：
  - `build_character_hook_ledger(run_sheet, state, character_sheets)`：从
    `hook_events` + `hook_status`/`hook_resolutions` 构建完整钩子账本（未决/已结算
    hook id、字段、文本摘要、角色 `secret_line` 列表）；
  - `evaluate_hook_consistency(ledger, declarations, nodes, ending)`：
    - 每个未决 hook 必须声明处置方式（`payoff/resolve/deferred/preserve/carry_over/
      closed/continue`），缺失返回 `story_chain.hook_undeclared`；
    - 非法处置 `story_chain.hook_invalid_declaration`；
    - 改写已结算 hook flags/状态 `story_chain.hook_flag_change`；
    - 候选含 `secret_line/hook_flags/ending_conditions` 等字段
      `story_chain.secret_line_modification`；
    - 候选文本包含角色/NPC 秘密原文 `story_chain.hook_secret_leak`；
  - `evaluate_chain_generation_candidate(..., require_hook_contract=True)` 与
    `evaluate_story_chain_bundle` 可透传钩子账本/声明并合并失败码。

## 3. 双前端

- legacy（`app/static/app.js` + `index.html`）：
  - 房间设置新增「允许临时发散分支」勾选，展示持久新链/临时分支禁用原因；
    饰演模式持久新链勾选框禁用；
  - 新走向按钮仅在 `session.state.story_chain_enabled === true` 可点击，禁用时显示
    `story_chain_disabled_reason`；保留临时发散入口展示与既有结局选择。
- React（`web/src/components/GameStage.tsx` + `api/game.ts`）：
  - 房间设置读取 `story_chain_can_enable / story_chain_disabled_reason /
    temporary_branch_enabled / temporary_branch_allowed`，饰演模式禁用并展示原因；
  - 新增临时分支开关；新走向按钮/提示展示禁用原因；`npm run build`（tsc + vite）通过。

## 4. 自动测试

- 新增 `tests/test_roleplay_story_chain_policy.py` 7 项：
  1. 策略默认（预设置信/调查开启/饰演关闭+禁用原因/临时分支默认与关闭）+ 设置/视图字段；
  2. 饰演模式 propose_story_chain/fork/generate/end 全部拦截，调查模式持久 fork 正常；
  3. 饰演模式临时 return 进入→分支内改写状态/钩子被拦→返回主线恢复正史键并保留摘要，
     run_sheet 与角色 `secret_line` 不变；
  4. `temporary_branch_enabled=false` 拦截临时分支；
  5. 钩子账本构建与一致性门禁（未声明/非法处置/改写已结算/改 secret_line/秘密泄漏/合法声明）；
  6. 饰演实验开关默认关闭、开启后仍需钩子声明，缺声明被质量门禁拒绝、声明完整通过；
  7. 双前端策略字段与禁用原因契约（legacy + React）。
- 既有 fork/story_chain 测试更新为调查模式资源；kp OOC 只读视图测试兼容新增策略字段。
- 门禁结果：
  - 全量 MySQL 随机顺序 + 覆盖率门禁：**1185 passed / 行覆盖率 86.77%**；
  - `scripts/layers.py check`：PASS（11 层 / 194 模块）；
  - 双前端构建：legacy（`npm run build`）与 React（`cd web && npm run build`，含
    `tsc --noEmit`）均通过；
  - `dev_up.py` 重启后四进程 `/health` 均 200。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/roleplay_story_chain_acceptance.py`；产物
  `data/golden/eval/roleplay_story_chain_acceptance_20261230.json`：**passed=true**。
- **饰演模式生成式房间**（含角色钩子 `important_person=失踪的哥哥` 与专属
  `secret_line`）：
  - 策略字段：`story_chain_enabled=false`、`story_chain_can_enable=false`、
    `STORY_CHAIN_DISABLED_FOR_PLAY_MODE`；`propose_story_chain` 工具被拦截并返回同码；
  - 进入真实分支 Agent 生成的临时发散 `return` 分支（实际生成 3 个临时节点）；
    分支期间写入临时 flags/hook_status 后，依次结算临时节点返回原主线目标 `kn_02a`；
  - 返回后正史受控状态键恢复（clues/flags/hook_status/hook_resolutions/conclusions/
    resolved_nodes/ending 字段）、临时动态节点从 overlay 清理、分支摘要保留在历史中；
  - 正史 `run_sheet`（case_facts/key_nodes/clues/endings/结局条件）完全不变；
    角色 `secret_line` 全程未变；
  - 继续真实模型推进 4 回合到达既有结局 `ending_escape`（属于原始 endings 集合，
    非分支生成结局）；无 `llm.fallback`。
- **调查模式生成式房间**：`propose_story_chain` 入队 `chain__1` → AgentJobWorker
  调真实分支 Agent 异步生成 3 个节点 → 链 `status=active`、`mode=persistent`、
  `quality_report.passed=true`（确定性质量审查），记录 `story.chain.ready` 事件。
