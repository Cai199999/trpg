# P2-2 评测/LLMOps 自动化收口（实现）

状态：**已完成（2026-12-31）**。共享 MySQL 容器停止期间，使用未登记端口 13306/13307 的
项目临时隔离 MySQL 实例完成全量测试与真实模型验收（验收后已停止并清理）。

## 覆盖内容

1. **评测数据集与基线版本化**
   - `app/domain/llmops.py`：`dataset_digest`（与条目顺序无关的内容摘要）、
     `baseline_digest`（排除时间戳的基线摘要）、`next_version_name`。
   - `app/application/llmops_service.py`：`register_dataset_version` 同内容幂等复用，
     内容变化自动 `v2+v3` 递增并归档旧 active；`register_baseline_version`
     绑定数据集版本、模型、指标、阈值快照；禁止 mock 基线激活；支持版本对比。
   - 迁移 `0046_llmops_automation`：`llmops_dataset_version`、`llmops_baseline_version`。
2. **rubric evaluator 校准与隔离**
   - `evaluate_rubric_calibration`：逐维样本数/MAE/完全一致/±1 一致/winner 一致率，
     任一不达标失败关闭；`evaluate_calibration_isolation`：盲评、仅可见内容、
     校准集与运行集不相交；默认记录同模告警，开启 `LLMOPS_RUBRIC_REQUIRE_DISTINCT_MODEL`
     后同模直接失败。
   - `llmops_rubric_calibration` 表 + `run_rubric_calibration` / `review_rubric_calibration`
     （未通过校准不能人工批准）。
3. **在线 canary + 自动回滚**
   - `assign_canary_variant` 稳定哈希分桶；`evaluate_canary_rollback` 按
     score/pass_rate/hard_fail/error 越界即 `rollback`，样本不足保持；
   - `llmops_canary_experiment` + `llmops_canary_observation`；回滚后新流量全部回基线；
     晋升需样本充足且无回滚触发；支持 stop。
4. **评测任务持久化 + 额度不足排队**
   - `llmops_eval_job`：幂等键、优先级、有界重试/死信、租约过期回收、取消；
   - 额度按当日 `llm_usage_record`（或注入 usage_provider）统计，超限入队即
     `waiting_quota`，到期后额度恢复自动刷新为 `queued` 继续执行；
   - `run_once_eval_job` / `run_eval_job_by_id` 同步受控路径。
5. **阈值复核留痕**
   - `build_threshold_changes` + `apply_threshold_changes` + `llmops_threshold_review`：
     无建议→`no_changes`，未批准→`kept`，显式批准才 `applied` 并返回权威覆盖。
6. **API（L8 注册）**
   - `/quality-platform/llmops/datasets|baselines|rubric-calibrations|canaries|eval-jobs|threshold-reviews`。
7. **测试与验收脚本**
   - `tests/test_llmops_automation.py`：版本幂等/递增、校准失败关闭与隔离、
     canary 分桶/自动回滚/晋升门禁、任务排队/重试/死信/取消/租约回收、阈值复核、API 冒烟。
   - `scripts/llmops_acceptance.py`：真实模型 rubric 校准 + 语义审核趋势新增 +
     基线校准 `--strict` 健康 + 版本化 + 任务额度排队验收。

## 验收结果（2026-12-31）

- 自动测试：全量 MySQL 随机顺序 + 覆盖率 **1242 passed / 86.85%**（门禁 85%）；
  `tests/test_llmops_automation.py` 5 项、`tests/test_first_token_metrics.py` 3 项、
  `tests/test_evolution_v2.py`（含流式首字）通过；`scripts/layers.py check` 11 层 / 211 模块 PASS。
- 迁移：0046 `llmops_automation` 随测试库初始化验证通过。
- 基线样本补齐（真实 `deepseek-flash`）：
  - `story_60`：4 房间 promote（22/26/20/24 回合，`ending_escape`，均 `review_ok=True`）；
  - `story_long`：4 房间 promote（26/26/24/... 回合，`ending_escape`）；首次并发执行时
    遇到临时 402 额度不足，失败后未覆盖原基线，重试成功；
  - `agent_ai_player`：4 房间 promote（AI 提议 3/5/... 次）。
  - 8 个基线样本数：`story_30/45/60/long=4`、`agent_story/host/kp=8`、`agent_ai_player=4`。
- `scripts/calibrate_flywheel_baselines.py --strict`：退出码 0；
  `total=8 loaded=8 missing=0 invalid=0 fresh=8 stale=0 below_min_samples=0 mock=0
  hard_gate_failed=0 threshold_review_count=0`，产物 `data/golden/flywheel/calibration_20261231.json`。
- 阈值复核：`decision=no_changes`、`change_count=0`，当前阈值未调整（无样本不足/过期/建议变更）。
- 真实模型验收 `data/golden/eval/llmops_acceptance_20261231.json`：`passed=true`
  - 数据集/基线版本化：同内容幂等复用、digest `4f52977d...`、8 个基线登记 active；
  - rubric 校准：4 样本 × 4 维度，`agreement_rate=0.9375`、`mae=0.625`、隔离通过
    （同模告警 `evaluator_same_model_as_generator`），人工复核 `approved`；
  - 首字速度：2 次流式样本 `first_token_ms=5296.6/2912.8`，avg **4104.7ms**、
    p50 **2912.8ms**、p95 **5296.6ms**，`streamed_rate=1.0`，
    `FIRST_TOKEN_TARGET_MS=6000` 下达标率 **100%**；
  - 语义审核趋势：真实 `deepseek-flash` 检出 `semantic.contradiction` 并新增记录 1 条；
  - 评测任务队列：额度不足任务入队即 `waiting_quota`（`quota_tokens_exceeded:9113>=1`），
    无额度任务执行 `calibration_report` 成功返回 8 基线摘要。

## 首字输出速度指标（2026-12-31 追加）

- `app/domain/llmops.py`：`summarize_first_token_timings` 与
  `first_token_timings_from_snapshots`，输出 `samples/avg_ms/p50_ms/p95_ms/max_ms/min_ms`、
  `narrate_first_token_ms_avg/p95`、`streamed_rate`、`modes`、`target_ms`、
  `within_target_rate`（目标由 `FIRST_TOKEN_TARGET_MS` 配置，默认 6000ms）。
- `GameService`：`phase_timings_ms` 新增玩家视角 `first_token_ms`（回合开始→首字，含
  plan/工具等待）、`narrate_first_token_ms`（叙事模型首字）、`first_token_mode`
  （`stream` / `buffered` / `stream_fallback` / `fallback`）；非流式/回退也显式记录，
  不伪装成流式样本。
- 飞轮：`summarize_room` 与 `aggregate` 新增 `first_token_samples`、`first_token_ms_avg/p50/p95/max`、
  `narrate_first_token_ms_avg/p95`、`first_token_streamed_rate/turns`、
  `first_token_within_target_rate` 等字段；报告 Markdown 增首字行；
  `host_interaction_flywheel` metrics 同步暴露。
- 质量中台：新增 `app/application/streaming_metrics_service.py`，
  `GET /api/v1/quality-platform/first-token`（avg/p50/p95/max、按日趋势、最近样本），
  `/quality-platform/summary` 增加 `first_token` 汇总。
- 验收：`scripts/llmops_acceptance.py` 新增真实 `deepseek-flash` 叙事流式首字速度测量检查
  （2 次样本，写入报告 `checks.first_token_speed`）。
- 测试：新增 `tests/test_first_token_metrics.py`；`tests/test_evolution_v2.py`
  流式首字断言扩展。

### 基线/验收中的首字观测说明

- 飞轮基线脚本走非流式 `session.action`，因此刷新后的 `v4_story_60` / `v4_story_long` 记录为
  `first_token_mode=buffered`（`streamed_rate=0`）：`first_token_ms_avg` 约 **15.5s / 14.8s**
  （玩家视角含 plan+完整叙事），`narrate_first_token_ms_avg` 约 **4.5s / 4.1s**（叙事阶段首段完成时间）。
- 真实 SSE 流式直测（`scripts/llmops_acceptance.py`）首字 avg **4104.7ms** / p50 **2912.8ms** /
  p95 **5296.6ms**，`streamed_rate=1.0`、目标 6000ms 达标率 100%；流式样本与 buffered 样本通过
  `first_token_mode` 区分，不混算流式比例。
