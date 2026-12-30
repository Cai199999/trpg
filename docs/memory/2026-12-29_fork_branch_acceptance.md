# P4 新走向（fork/ending）实施与真实验收（2026-12-29）

> 目标：玩家可在游戏中触发新走向，在同一故事世界与状态下生成完整新主线链路（新节点、新线索/证据、
> 新结局），不是独立故事/新房间；动态分支 Agent 不取消、不替换，仍是同一 `DynamicBranchService`。

## 实现摘要

1. **领域状态**（`app/domain/dynamic_branch.py`）
   - `dynamic_branch.v2`：`mode=return|fork|ending`、`role=new_mainline`、`archived_path`
     （`archive_mainline_path` 归档分叉点后未走原主线节点，不删除不改正史）、`pre_fork_state`、
     `continuations`、`branch_facts`、`ending_id`。
   - `authorize_branch_facts`：分支 Agent 提议的新线索/事实/证物统一校验 `origin=branch`、
     `branch_id`、`source_node_id`；拒绝秘密长片段重合、直接否定 `case_facts`、重复文本；
     由服务端分配 `branch_<kind>__<branch__id>__<n>`。
   - `fork_rollback_status` / `rollback_branch`：仅在未发现分支线索/未收束前允许回滚，恢复
     `pre_fork_state` 并清理 overlay 中的分支节点/线索；历史保留只读归档。
   - `branch_view_payload`：前端视图隐藏 `archived_path` 内容与未发现事实全文。

2. **动态分支 Agent 服务**（`app/application/dynamic_branch_service.py`）
   - 同一 Agent 支持 `return / fork / continue / ending` 运行模式；提示词按模式区分（return 临时侧场景；
     fork/continue 新主线走向 + `new_clues`；ending 收束新结局）。
   - 用量账本用途：`branch_agent:plan`（初始）、`branch_agent:continue`（续写下一段）、
     `branch_agent:ending`（收束结局）；context 增加 `existing_direction_nodes`、
     `existing_branch_facts`、`archived_mainline_titles`、`case_facts_hidden` 等只读上下文。

3. **物化 / 结算 / 入口**
   - `materialize_branch_nodes` 按 mode 决定是否强制返回边；fork/ending 末尾节点不强制返回。
   - `registry.py`：新走向节点无预生成后继时 `_continue_fork_direction` 调动态分支 Agent 按需续写或
     收束；收束生成 `ending_branch__<branch_id>`（`kind=generated`, `origin=branch`），跳过原预设
     结局选择；新走向节点不触发预设终局抉择等待；`_grant_clue` 标记分支事实已发现。
   - `GameService` 新增 `start_fork_branch / end_fork_branch / rollback_fork_branch`；
     Routes 新增 `POST /api/v1/rooms/{id}/branches/fork|end|rollback`；上下文/提示告知 GM
     新走向语义，禁止在新走向节点提议 `dynamic_node` 或提前写预设结局。
   - 双前端（`app/static/app.js` 与 `web/src/components/GameStage.tsx`）新增新走向面板：
     开启确认（离开当前主线方向、原线归档）、节点进度/回合/归档计数、已发现分支线索、
     收束为新结局/回滚入口；自由输入保留。
   - 配置：`story_dynamic_branch_fork_max_nodes=12`、`_max_turns=12`、`_token_budget=48000`、
     `_step_nodes=1`。

4. **评测门禁**（`app/application/branch_eval_platform.py`）
   - `branch_evaluation.v2`：return 保留 `branch.exit_missing`；fork/ending 启用
     `branch.archive_missing`、`branch.continuation_missing`、`branch.fact_contradiction`，
     `branch.fact_unauthorized` 按分支来源授权校验；rubric（`branch_rubric.v2`）增加
     `new_direction_continuity`、`new_fact_grounding`、`ending_reachability`。

## 测试与验收

- 新增 `tests/test_fork_branch.py`（11 项）：归档、分支事实授权/拒绝、回滚、续写计数、
  Agent 多模式提示与用途入账、完整 fork→按需续写→分支事实发现→新结局链路、回滚链路与
  不可逆拦截、评测新门槛、视图脱敏、路由入口（fork/rollback/end）。
- 全量测试 **1107 passed**；`scripts/layers.py check` PASS；旧前端与 React 构建及 `tsc` 通过。
- 真实模型验收（`deepseek-flash`，`.venv/bin/python scripts/fork_branch_acceptance.py`）：
  产物 `data/golden/eval/fork_branch_acceptance_20261229.json`，`passed=true`。
  - 2 个新生成房间、3 条新走向（含 1 次真实回滚）、8 个真实行动回合；
  - 房间 1：新走向归档原主线 3 节点，按需续写 2 次（共 5 节点），授权分支事实 8 条，
    以 `end_fork_branch` 收束为「潮满时封口：灯油暗道与守塔人的归处」；
  - 房间 2：首次新走向立即回滚成功（current_node 回到 `kn_01`），再次开启新走向归档 4 节点、
    按需续写 2 次（共 5 节点），收束为「潮水合上的编号」；
  - 原 `case_facts` 与正史线索数量未变；事件 `story.branch.entered/fact.authorized/exited` 审计齐全；
    用量账本记录 `branch_agent:plan` / `continue` / `ending`；评测硬门槛两房间均通过。

## 验收说明

真实模型逐回合叙事已检查：新走向节点按玩家行动推进并在后续回合由动态分支 Agent 继续生成，
分支线索通过既有检定/发现机制进入状态；结局摘要兑现新走向中的选择与代价。
验收使用真实 `deepseek-flash`，未回退 mock。
