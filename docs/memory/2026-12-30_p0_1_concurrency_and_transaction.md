# P0-1 运行期并发与事务边界收口（2026-12-30）

> 对应演进计划第十三节 P0-1 / 第十四节第 1 项。
> 目标：开局正式故事生成不再占用数据库长事务；所有房间 JSON 写入具备乐观并发
> 与受控字段级 patch 语义，禁止旧快照整行覆盖新提交状态。

## 1. 根因回顾

- `story_45` 基线刷新失败（2026-12-29）根因：异步 `TitleAgentService` 与开局
  `_finalize_generated_story` 并发，读旧 draft → 调模型 → 整行写回覆盖正式故事。
- 更深层：`GameService.start()` 在 `db_session()` 内跨越 `StoryPrefetchService.wait`
  与正式故事生成 LLM 调用，事务/连接长时间打开；其他异步/后台写者（标题、故事
  链路任务、AI 玩家调度、轮次超时、动态分支）也存在「读旧 JSON → 整行写回」风险。

## 2. 实现内容

### 2.1 房间状态乐观并发（`room.state_version`）

- 迁移 `0040_room_state_version`：`room.state_version INTEGER NOT NULL DEFAULT 0`；
  `Room` 模型新增 `state_version`。
- `GameRepository._write_room_json`（`update_state` / `update_run_sheet` 共用）：
  - 以 `WHERE id=? AND state_version=?` 条件更新并 `state_version+1`；
  - 版本冲突时行锁读取最新房间，按顶层字段计算本次相对旧快照的变化集合：
    - 仅合并本写入修改的字段；并发修改的其他字段保留；
    - 同一字段被并发修改且值不同，或本写入删除的字段已被并发修改时，抛
      `StaleRoomStateError`（`ROOM_STATE_CONFLICT`，409，带冲突字段列表），
      不做静默覆盖；
  - 写后用 `set_committed_value` 同步当前会话对象，避免 `expire` 导致会话关闭后
    访问旧对象触发 `DetachedInstanceError`。
- 新增 `lock_room`（`SELECT ... FOR UPDATE` + `populate_existing`）、
  `patch_state` / `patch_run_sheet`（行锁读最新 → 受控 patch → 版本化写回）。

### 2.2 `GameService.start()` 事务拆分

拆为四段，LLM 与检索均不在写事务/行锁内：

1. 短事务：校验开局条件（只读校验，不提前修改房主 ready）+ 组装正式故事生成请求
   `_prepare_generated_story`；
2. 事务外：等待预生成或调用故事生成模型 `_generate_formal_story`（真实模型/分层/
   确定性路径与预生成命中语义保持不变）；
3. 短事务：`lock_room` 行锁读取最新房间 → 重新校验 → `_apply_generated_story`
   基于最新状态合并受控字段写入正式故事/状态/场景/事件 → 状态切换与开局事件；
4. 事务外：开场叙事 LLM；
5. 短事务（行锁）：写开场叙事事件、行动选项、快照与埋点；随后独立的短读事务
   （3b）组装开场上下文（检索/投影/故事说明不再占用房间行锁）。

- `_finalize_generated_story` 保留为兼容入口，内部委托 `_prepare_generated_story` /
  `_generate_formal_story` / `_apply_generated_story`。
- 生成期间完成的标题 Agent 结果、世界时钟推进、设置/偏好等受控字段在 finalize
  写回时保留；生成期间并发写入的 `title_fallback` 等字段不回退。

### 2.3 写者审计与收口

| 写者 | 原风险 | 处理 |
|---|---|---|
| `GameService.start()` | 事务跨故事生成 LLM | 拆分短事务，生成在事务外（本次核心） |
| `TitleAgentService` | 旧 draft 覆盖正式故事 | 行锁 + `update_run_sheet`/`update_state` 版本化写回 |
| `StoryPrefetchService` | 仅内存缓存，不写库 | 审计确认无 DB 写入，保持 |
| `ActionOptionAgent` | 仅内存 Future/缓存，不写库 | 审计确认无 DB 写入，保持 |
| `StoryChainJobService` | 超时/完成/失败三处无锁整行写回 | 三处 `with_for_update=True` 行锁读取最新状态后写回 |
| 动态分支 / 新链（`resolve_node`） | 工具内更新房间状态 | 经 `update_state` 获得乐观并发 + 字段级合并保护；分支规划 LLM 仍在请求事务内的深层改造列为 P0-1 后续项 |
| `WorldClockWorker` | 已行锁推进 | 保持行锁；写回经版本化 `update_state` |
| `TurnTimeoutWorker` / `AIPlayerWorker` | 直接 `room.state_json = state` | 全部改用 `update_state`；LLM 后写入改用 `patch_state` 行锁 patch |
| `CharacterAgentService` 持久化 | 无锁读改写 | 写事务行锁 |
| `PrepCharacterService` 生成/选用 | 无锁读改写 | 写事务行锁 |
| `TurnSettlementService.restore_snapshot` | 直接整行恢复 | 改用版本化 `update_state` |
| `GameService` 检查点恢复 / 内容视图回填 / `NarrativePlaytestService` 注入 | 直接整行写 `state_json`/`run_sheet_json` | 改用版本化 `update_run_sheet`/`update_state` |
| 经验/调优/基线校准回写 | 只写各自表 | 审计确认不写房间 JSON |

## 3. 自动测试

新增 `tests/test_room_concurrency.py` 4 项：

1. 旧快照写入不同字段：按受控 patch 合并，双方字段均保留，版本递增；
2. 旧快照写入同字段：抛 `StaleRoomStateError`，数据库保留并发新值；
3. 两个线程并发 `patch_state` 写不同字段：行锁串行化，双方字段均保留，版本 +2；
4. 开局长事务测试：故事生成回调内 `db_session_depth() == 0`（无打开事务），
   生成期间另一写者可立即行锁写入同一房间（<2s），finalize 写回保留该并发字段。

另修复飞轮晋升门禁的样本量归一化缺陷（`compare_to_baseline`）：

- 计数量（矛盾/工具失败/引导耗尽/伏笔超期/生成审查 warning）跨房间求和，旧基线
  2 间、新候选 4 间时总数翻倍会被误判回归；现按 `summary.rooms` 归一化为每房间均值
  再与阈值比较，`deltas` 同步输出每房间均值差值；
- 新增 `tests/test_story_flywheel_v4.py` 2 项：不同房间数归一化不误判 + 同房间数退化
  仍检出；`story_tier_baseline.py --rejudge <report.json>` 可不调用模型按最新门禁重判
  已有真实模型明细并决定是否晋升。

门禁结果（最终代码）：

- 全量 MySQL（随机顺序 + 覆盖率门禁）：
  **1157 passed / 行覆盖率 86.62%**（`--cov-fail-under=85` 通过）；
- `python scripts/layers.py check`：PASS（11 层 / 189 模块）；
- `scripts/dev_up.py` 重启后 coc/dnd/custom/portal `/health` 均 200。

## 4. 真实模型验收（`deepseek-flash`）

- 首次刷新与并发测试共用 `trpg_test` 导致 DDL 冲突失败（未产出基线），随后单独
  重跑：`refresh_flywheel_baselines.py --target story_45 --rooms 4`，耗时 1494.7s；
- 4 间真实 `deepseek-flash` 新房间全部完成（16–18 回合，4 间合计 144 次模型调用）：
  - 4/4 正式故事节点（`kn_01..kn_08/09`），无 `kn_draft`；
  - 4/4 结局 `ending_escape`，无 `ending_generated` 兜底；
  - 4/4 `story_planning_consistency_ok=true`、`story_planning_consistency_errors=0`；
  - `hard_flywheel.passed=true`、`errors/llm_errors/llm_fallbacks` 均为 0；
- 原对比误判 `foreshadowing_overdue` 回归（旧基线 2 间共 2 条 vs 本次 4 间共 4 条，
  每间均值均为 1.0）。修复按房间数归一化后用 `--rejudge` 对同一批真实模型明细重判：
  - `promotion=promote`、`hard_pass=true`、`regression=false`、`score=1.0`
    （旧基线 1.0），`deltas.foreshadowing_overdue=0.0`、`deltas.contradictions=-0.5`；
  - 更新 `data/golden/flywheel/v4_story_45.json` 与 `.md`（保留原拒绝产物
    `v4_story_45_rejected.json` 供追溯）；
- 校准报告 `data/golden/flywheel/calibration_20261230.json`：
  8 基线全部 fresh、mock=0、hard_gate_failed=0、`below_min_samples` 由 4 降为 3
  （剩余 story_60 / story_long / agent_ai_player），`threshold_review_count=0`；
- 验收产物：`data/golden/eval/p0_1_story45_acceptance_20261230.json`（`passed=true`）；
  运行报告 `data/golden/eval/flywheel_refresh_story45_20261230.json` 保留首次真实运行
  原始结果（含 DDL 冲突与门禁重判说明）。
