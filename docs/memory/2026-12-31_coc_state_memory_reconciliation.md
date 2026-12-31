# CoC 状态/记忆对账（2026-12-31）

目标：按用户 CoC 专注顺序第二项，把运行态状态账本与记忆层（分层故事记忆、legacy 摘要、RAG 引用、
终局归档）对齐，并把对账纳入 CoC 评测集逐回合门禁。

## 1. 通用内核能力：`MemoryReconciliationService`

新增 `app/application/memory_reconciliation_service.py`（共享能力，无 CoC 术语/模式分支；层 L5）：

- `inspect(room_id)`：只读检查，返回 `memory_reconciliation.v1` 报告；
- `reconcile(room_id, repair=True)`：修复可重建派生记忆并返回 repairs/post_issues；
- 检查范围：
  1. **StoryMemorySummary 当前作用域**
     - 必须覆盖状态推导出的全部 small/big/global 阶段；缺阶段/多余阶段/重复 active 版本；
     - `source_event_ids` 必须存在于房间事件账本；
     - `clue_ids / evidence.clue_ids` 必须是已发现线索；
     - `node_id / evidence.node_ids` 必须是已到达节点；
     - active 摘要文本不得包含私有秘密词（`collect_privacy_terms`）；
     - LLM 摘要经 `validate_llm_summary` 复验（长度/秘密/隐藏角色/未来节点标题/未知节点线索引用）；
     - 确定性摘要的文本与当前状态重渲染一致；当前阶段证据线索无缺失。
     - 非当前作用域 active 行仍检查重复 active、事件引用与秘密泄露。
  2. **legacy `memory.summary` 事件**：校验 payload 的 `clue_ids / resolved_nodes` 是否是
     该事件 seq 之前已经发生的事实（历史账本口径）；审计事件不可变，只检测不修复。
  3. **RAG 检索日志**：最近 200 条日志的 candidate/injection/usage seq 与 event_id 必须存在于
     房间事件账本，且 used_seqs 不得越出 injected seqs；审计日志不可变，只检测不修复。
  4. **终局归档 `SessionArchive`**：ended 房间的 run_sheet_summary 线索/节点/结局、
     transcript turn_count/ending/world_clock_min 必须与当前房间状态一致；可修复时调用
     `MemoryService.archive_room` 同步重建。
- 修复策略：过期/不安全/重复 active 摘要降级为 `discarded` / `superseded`，然后通过
  `StoryMemoryService.update_room_memory(schedule_async=False)` 按权威状态重建确定性摘要；
  legacy/RAG 等审计不一致保持原样并在 `post_issues` 中如实暴露（不假装修复）。

## 2. 对账暴露并修复的共享记忆缺口

1. **阶段消失后的 active 残留**：分支/跳节点导致某个大阶段（如 `big:act2` 被跳过）不再出现在
   `derive_stage_plan` 时，旧 active 摘要仍残留。`StoryMemoryService.update_room_memory` 现在会把
   当前作用域内不在预期阶段集合的 active 摘要降级为 `superseded`（返回值增加 `retired` 明细），
   保证 active 集合与状态推导阶段集合一致。
2. **截断文本隐藏证据变化**：`_write_summary` 原先只比较 `text` 相同就跳过去重写入；当摘要文本
   被 max_chars 截断、而新线索只改变了 evidence/clue_ids 时，旧 active 证据会滞后。现在相同判断
   同时比较 `clue_ids`、`evidence_json`、`node_id`，证据变化会正常写新版本并降级旧版本。
   该问题由 `golden_sleepless_castle` 结局回合 `clue_09` 被对账捕获。

## 3. CoC 评测集接入

- `eval_data.json` 三条场景（两黄金 + 32 回合长局）增加 `memory_reconcile_every_turn: true`；
- `run_scenario` 每回合调用 `MemoryReconciliationService.inspect`，报告新增
  `memory_reconciliation`（逐回合 ok/issues、最终 checked/issue_count）；
- `run_red_line_suite` 结束也执行一次记忆对账，问题计入红线失败；
- `capability_card.json` 新增不变量 `state_memory_reconciles`；能力边界卡文档同步更新。

## 4. 测试与验收

- 新增 `tests/test_memory_reconciliation.py`（4 项）：
  - 注入 stale LLM 摘要（秘密泄露 + 未知线索）+ 重复 active + 缺阶段 + 另阶段降级 → 全部检出，
    `repair=True` 后 active 仅剩干净的确定性摘要、秘密不落库；
  - legacy `memory.summary` 与 RAG 日志假引用 → 检出且标记不可修复，修复后审计原样、仍如实报错；
  - 终局归档漂移（state/transcript 修改）→ `session_archive_stale` 检出并同步修复；
  - Custom 房间通用链路对账干净。
- 定向：`tests/test_coc_eval_suite.py` + `tests/test_memory_reconciliation.py` +
  `tests/test_story_memory.py` = **19 passed**。
- 真实模型验收（deepseek-flash）：
  `scripts/coc_eval_suite.py --live --scenario golden_thirteenth_bell --no-red-lines`
  **passed=true**，6 回合，`ending_silence`，`reconciliation.ok=true`、
  `memory_reconciliation.ok=true`、0 记忆问题；产物
  `data/golden/eval/coc_eval_suite_live_20261231.json`。
- 全量 MySQL 测试：**1267 passed / 86.86%**（`--cov=app --cov-fail-under=85`）。
- `scripts/layers.py check`：11 层 / 239 模块 PASS。
- `scripts/architecture_boundary_check.py --strict`：`passed=true`。
