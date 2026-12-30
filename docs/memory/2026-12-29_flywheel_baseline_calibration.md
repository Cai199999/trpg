# 飞轮基线刷新入口与阈值校准（2026-12-29）

> 对应演进计划：真实模型基线刷新与阈值校准入口（承接 11.19 基线过期/样本告警）。

## 新增能力

1. **基线校准服务** `app/application/flywheel_calibration_service.py`
   - 扫描 `data/golden/flywheel/` 的四档故事与四个 Agent 基线；
   - 输出：模型/provider、生成时间、age_days、新鲜度（fresh/stale）、样本数与
     `below_min_samples`、mock 标记、硬门槛、issues；
   - 对故事档位读取每个房间 `details[].metrics` 分布（mean/std/min/max/values），
     按 `STORY_THRESHOLD_METRICS` 对照当前阈值，给出
     `max(当前阈值, ceil/round(1.5 × 房间样本 std))` 建议值；`completion_rate`
     在缺少 per-room 字段时由 `completed` 派生；
   - 对 Agent 子飞轮使用 `AGENT_COMPARE_RULES`（从 domain/story_flywheel.py 抽出的
     共享规则数据）对照阈值与 summary 基线值；
   - 只输出建议，不自动修改阈值或基线文件；`flywheel_calibration_sigma_multiplier=1.5`
     配置化。
2. **入口**
   - CLI：`scripts/calibrate_flywheel_baselines.py [--json-out] [--strict]`；
   - API：`GET /api/v1/quality-platform/baselines/calibration`，并纳入
     `/quality-platform/summary` 的 `baseline_calibration` 摘要；
   - 质量中台页面新增「飞轮基线校准（新鲜度/样本量/阈值建议）」表格。
3. **真实模型刷新入口** `scripts/refresh_flywheel_baselines.py`
   - 目标：`story_30/45/60/long`、`agent_story/agent_host`（split 脚本派生）、
     `agent_kp`（复用四档房间）、`agent_ai_player`；`--target all` 按依赖顺序编排；
   - 默认强制新房间样本数不低于 `flywheel_baseline_min_samples`（4），低于需显式
     `--allow-below-min-samples`；`--dry-run` 输出完整命令计划；
   - 运行结束调用校准服务，把 `calibration_summary`/`threshold_reviews` 与
     每步 returncode/耗时写入报告；真实模型未配置时拒绝执行（不静默 mock）。

## 实跑记录（2026-12-29）

- **校准报告**（读取现有真实 deepseek-flash 基线）：
  `data/golden/flywheel/calibration_20261229.json`
  - 8 个基线全部加载、全部 fresh（60 天阈值内）、无 mock、硬门槛全通过；
  - 5 个基线样本数低于 4（story_30=3，story_45=2，story_60=2，story_long=1，
    agent_ai_player=1），已列为建议补样本；
  - 1 条阈值复核建议：`story_45 max_contradiction_increase` 当前 1，
    房间样本 std=0.707 → 建议 2。
- **刷新入口真实模型试跑（首次）**（`--target story_30 --rooms 1 --allow-below-min-samples`）：
  实际调用 deepseek-flash 运行 1 间新房间，在 99.5 秒后因上游
  `402 模型额度不足` 失败（`returncode=1`，失败报告
  `data/golden/eval/flywheel_refresh_acceptance_20261229.json`）；
  按项目规则如实记录失败，未回退 mock、未覆盖既有基线。
- **额度恢复后补齐 story_30 基线**（2026-12-29，`deepseek-flash`，4 间新房间）：
  `refresh_flywheel_baselines.py --target story_30 --rooms 4 --out-dir data/golden/flywheel`
  **passed=true**，耗时 482.5 秒；`v4_story_30.json` 已更新为 4 房间基线
  （generated_at=2026-12-29T15:03:33，completion_rate/recall/anchor/clue_visibility/
  story_depth 均 1.0，contradictions 0，tool_failures 0，promotion=promote），
  报告 `data/golden/eval/flywheel_refresh_story30_20261229.json`；
  校准报告刷新后 `below_min_samples` 由 5 降为 4（剩余 story_45/story_60/
  story_long/agent_ai_player）。
- 单元测试：`tests/test_flywheel_calibration.py` 5 项（分布/阈值建议/健康统计、
  API/summary、dry-run 与最小样本强制、CLI 严格模式、刷新编排与校准报告）；
  相关飞轮回归 24 passed。

- **story_45 4 房间真实刷新（2026-12-29）**：
  `refresh_flywheel_baselines.py --target story_45 --rooms 4` 完成 4 间真实
  `deepseek-flash` 房间（923.9 秒），但第 2 间（index 1）出现
  `story_planning_consistency_ok=false`（`rolling_plan_waves=0`，
  `story_planning_consistency_errors=0`，即故事规划/consistency_check 未产出），
  硬门槛 `故事规划一致性检查未通过`，晋升决策 **reject**（score 0.963 < 基线 1.0）；
  既有 2 房间 `v4_story_45.json` 保留未覆盖，新结果写入
  `data/golden/flywheel/v4_story_45_rejected.json`，刷新报告
  `data/golden/eval/flywheel_refresh_story45_20261229.json`（passed=false）。
  该失败说明质量门禁有效阻止了带硬门槛缺陷的基线晋升，后续需先排查规划一致性
  未产出原因再重跑，不盲目覆盖旧基线。
- **story_45 reject 根因排查（2026-12-29）**：
  - 失败房间 `tier_story_45_20261229_150528_r2_out.json` 显示 turn=1、节点为
    `kn_draft`（故事筹备）、`ending_generated`、`story_planning_rolling_waves=0`、
    `story_planning_consistency_errors=0`、`story_scene_plan_coverage=0`，
    说明 finalize 后房间 `run_sheet` 仍是 draft 占位，而不是生成后的正式故事。
  - 根因：异步 `TitleAgentService._run` 与开局 `_finalize_generated_story` 并发。
    Title Agent 第一段事务读取 draft 大纲后调用模型；`start()` 在较长的 finalize
    事务中生成并写入正式 `run_sheet/state`；Title Agent 第二段事务若在 finalize
    提交前读到旧 draft，提交时的整行 `run_sheet_json/state_json` 更新会把正式故事
    覆盖回 draft（标题则来自 draft 大纲）。
  - 修复：Title Agent 成功/失败更新房间时改为 `session.get(..., with_for_update=True)`
    行锁读取最新 room；GameService `_finalize_generated_story` 在写回前也用
    `SELECT ... FOR UPDATE` 读取最新 title 字段并合并，避免双向覆盖；
    新增回归测试 `tests/test_title_finalize_race.py` 构造“未提交 finalize 持有行锁 +
    Title Agent 第二段更新被阻塞后提交”的并发场景，断言正式 `run_sheet/state` 不被
    draft 覆盖且标题正常写入。回归测试已执行通过（1 passed），标题相关测试
    `test_room_character_and_title.py` 6 passed、生成式 AI 角色测试 12 passed。


- **story_45 刷新复测与门禁归一化修复（2026-12-30）**：
  - 修复 `GameService.start()` 长事务与房间状态乐观并发后，单独重跑 `deepseek-flash`
    story_45 4 房间（1494.7s）全部完成：4/4 正式节点、`story_planning_consistency_ok=true`、
    无 `kn_draft/ending_generated`、`hard_flywheel.passed=true`。
  - 原晋升对比因旧基线 2 间、新候选 4 间把跨房间求和计数直接比较，误判
    `foreshadowing_overdue` 回归（2→4，但每间均值均为 1.0）。修复
    `compare_to_baseline` 对计数量按 `summary.rooms` 归一化为每房间均值后比较，
    新增 `story_tier_baseline.py --rejudge` 重判同一批真实模型明细：
    `promotion=promote`、`hard_pass=true`、`regression=false`、`score=1.0`，
    `v4_story_45.json` 更新为 4 房间基线（`v4_story_45_rejected.json` 保留追溯）。
  - 校准报告 `data/golden/flywheel/calibration_20261230.json`：8 基线 fresh、
    `below_min_samples` 4→3（剩余 story_60/long/agent_ai_player）、
    `threshold_review_count=0`；验收产物
    `data/golden/eval/p0_1_story45_acceptance_20261230.json` passed=true。
  - 全量测试 1157 passed / 覆盖率 86.62%；详见
    `docs/memory/2026-12-30_p0_1_concurrency_and_transaction.md`。
