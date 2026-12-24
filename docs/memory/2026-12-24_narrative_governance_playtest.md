# 叙事质量中台下一阶段：扩样降噪、治理与对局试玩（2026-12-24）

> 对应推进计划第六节：6.1 评测信号扩样与降噪、6.2 经验卡归因/多样性/holdout 轮换、
> 6.3 对局体验数据纳入飞轮。人工校准集与 finding 词表闭集按约定本轮不做。

## 1. 6.1 评测信号扩样与降噪

- **配置**（`app/config.py`）：
  - `narrative_regression_samples_per_case=3`（默认每条用例 3 次独立生成）；
  - `narrative_regression_use_stage_cache=False`（回归生成关闭阶段缓存，确保多样本真正独立）；
  - `narrative_regression_schedule_include_holdout=False`（调度日常运行默认不重复消耗留出集）；
  - 多样性参数 `narrative_regression_diversity_similarity_limit=0.75`、`delta_limit=0.2`。
- **入队/API/CLI 参数**：`samples_per_case`、`include_holdout`、`playtest_turns`；CLI 对应 `--samples-per-case`、`--no-holdout`、`--playtest-turns`。
- **多样本聚合**：每个用例按样本生成并评测，保留逐样本 `samples`（`evaluation_id`/`artifact_id`/`score`/`passed`/`hard_gate_failed`/模型/耗时），用例摘要提供 `evaluation_ids`、`artifact_ids`、`score` 均值、`pass_rate`、硬门槛并集；兼容旧字段 `evaluation_id`/`artifact_id`（取首样本）。
- **统计化决策**（`decide_narrative_regression`）：
  - `_metrics` 增加 `score_values`、`dimension_values`、`score_std`、`dimension_stds`；
  - 多样本下分数/维度下降需同时超过阈值并且 `|delta| ≥ 1.96 * SE`（Welch 近似 95% 置信）才触发 rollback；不显著但超阈值的波动记入 `ignored_dimension_drops`；
  - 单样本沿用旧阈值语义；`statistics` 与 `ignored_dimension_drops` 已透出到 comparison/split 结果。
- **配对**：基线/候选按用例合并双方全部样本评测 ID；旧单样本基线（仅 `evaluation_id`）仍可配对。
- **跨故事多样性**（`narrative_quality_platform.py`）：
  - `compute_story_diversity`：字符 5-gram Jaccard 计算平均/最大/最小相似度、完全相同对、共享 n-gram 比例，并可按 `case_id` 输出分组合；
  - `evaluate_diversity_guard`：候选相似度过高（无基线时 ≥ 0.75）或较基线上升 ≥ 0.2 时阻断 promote 并写明原因；基线同样模板化且候选未恶化时不会误伤；
  - 回归结果记录 `diversity.candidate/baseline/guard`；阻断时最终决策改为 `reject`。

## 2. 6.2 经验卡单卡归因、精简与跨故事多样性治理

- **单卡归因**（`NarrativeRegressionService.attribute_experiences`）：
  - 以整包 active 为 reference，逐卡做 leave-one-out 消融（`experience_ids` 可限定基准集合）；
  - `contribution_score = -score_delta`（ablation 去除该卡相对 reference 的分数变化取负）：正贡献 = 该卡有帮助，负贡献 = 去掉后更好/有害；
  - 结果按贡献排序，记录分数/通过率/硬门槛/维度变化与决策；低于 `-prune_threshold` 进入 `suggested_retire_ids`；
  - `apply_prune=true` 时按 `retired` 回写经验卡生命周期，并返回 `pruned` 审计；
  - 新表 `narrative_experience_attribution`（迁移 `0035_narrative_governance_playtest`）；
  - API：`POST/GET /api/v1/quality-platform/attributions`；CLI：`--attribute [--reference-run-id] [--max-cards] [--prune-threshold] [--apply-prune]`；
  - 生成上下文支持指定 active 子集（`generation_context_for_ids`），保证消融运行只注入子集约束。
- **留出集轮换**：
  - `rotate_holdout`：校验新用例全部 `split=holdout` 且不与回归用例 ID 冲突；封存旧 holdout 到 `narrative_holdout_archive`（epoch/版本/原因），替换用例并递增 suite 版本；
  - API：`POST /regression-suites/{id}/holdout-rotate`、`GET /regression-suites/{id}/holdout-archive`；CLI：`--rotate-holdout-file`、`--holdout-reason`；
  - 调度运行默认 `include_holdout=false`，手动完整验证可显式带留出集。

## 3. 6.3 对局体验数据纳入飞轮

- **服务**（`app/application/narrative_playtest_service.py`）：
  - `run_for_case`：真实模型生成故事（拒绝 mock 回退）→ `run_playtest`；
  - `run_playtest`：创建真实房间（按故事规则集匹配内容包与预置角色）→ 注入结构化故事并保留筹备/发布状态 → `GameService.start` 开局 → 由 AI 玩家真实模型生成行动（或注入脚本化 action_provider）推进指定回合 → 调用 `GameService.act` 并逐回合采集事件与状态；
  - 每回合记录 action、叙事、检定/失败数、状态是否变化、失败检定是否无代价、线索/结论进度、当前节点、是否结束；
  - 汇总指标：回合数、结局、线索/结论覆盖、节点推进、检定与失败检定、失败检定无后果次数、重复行动、叙事句子重复率、真相/秘密泄露命中、提前结局、事件数；
  - 红线门禁：`no_failed_check_without_consequence`、`no_repeated_action`、`narration_not_repetitive`、`no_truth_or_secret_leak`、`ending_not_premature`；输出 `red_line_failed`；
  - 归档 `room_report` 供叠加既有房间结构指标；报告带 `schema_version=narrative_playtest_report.v1`、`playtest_version=playtest.v1`、模型与回合数血缘；
  - 新表 `narrative_playtest_report`（迁移 `0035`）；API：`POST/GET /quality-platform/playtests`、`GET /quality-platform/playtests/{id}`；`/quality-platform/summary` 增加 `narrative_playtests` 汇总；
  - 回归运行支持 `playtest_turns`：对首样本生成故事执行试玩，结果写入 `playtests` 并关联 `artifact_id`/`evaluation_id`/`regression_run_id`；
  - 飞轮聚合汇总增加 `narrative_playtests`，报告 Markdown 增加对局试玩区块。

## 4. 数据库与层治理

- 迁移 `0035_narrative_governance_playtest`：新增 `narrative_experience_attribution`、`narrative_holdout_archive`、`narrative_playtest_report` 三张表与索引（已通过 SQLite 与 MySQL 8 迁移测试）。
- `narrative_playtest_service.py` 已注册到 L8；`scripts/layers.py check` PASS（11 层 / 171 模块 / 0 未归属）。

## 5. 测试

- 新增 `tests/test_narrative_governance_playtest.py`（10 项）：多种本聚合与配对、采样参数校验与阶段缓存关闭、`include_holdout` 过滤、统计显著性忽略噪声波动、多样性指标与门禁、多样性拦截 promote、holdout 轮换与封存、经验卡 leave-one-out 归因与 prune、回归试玩关联血缘、真实房间逐回合试玩采集与 API/汇总。
- 补充测试：结论字段别名与 `unlocks` 类型归一（`test_p2_content_depth.py`）、outline 提示词结论要求（`test_story_stage_llm.py`）。
- 全量测试：`python -m pytest -q` → **1066 passed, 5 warnings**；MySQL 集成迁移 3 项通过。

## 6. 真实模型验收（2026-12-24，`deepseek-flash`）

### 6.1 多种本回归（suite 4「跨故事叙事质量回归集 v4（多样本）」，2 用例 × 3 样本）

- 基线 run 7（none，`data/golden/eval/narrative_regression_baseline_v4_20261224.json`）：
  - `reg_tide_lantern`：样本 79/82/87，平均 82.67，通过率 0%，硬门槛失败样本含 SAN/NPC 占位与超知；
  - `holdout_clockmaker_floor`：样本 84/94/82，平均 86.67，通过率 33.3%，硬门槛失败样本含 SAN/矛盾证词；
  - 多样性：6 篇平均相似度 0.0183、完全相同对 0。
- 候选 run 8（active 23 条经验，fingerprint `594ee5d5cfb7e9ea`，`data/golden/eval/narrative_regression_active_v4_20261224.json`）：
  - `reg_tide_lantern`：样本 86/85/87，平均 86.0，通过率 33.3%；
  - `holdout_clockmaker_floor`：样本 86/84/94，平均 88.0，通过率 33.3%；
  - 总体：平均分 87.0（+2.33），通过率 33.3%（+16.6pp），硬门槛失败样本 -1；维度变化 `san_endings` +0.7、`clue_diversity` +0.5、`content_fidelity` +0.3、`pacing_playtest` +0.3、`narrative_craft` +0.1、`npc_specificity` 0、`style_originality` -0.1（未达显著回退）；
  - 分集：regression `promote`；holdout 因平均分提升 +1.33 未达 promote 阈值而 `reject`，但无回退故过拟合门禁放行；
  - 多样性：候选平均相似度 0.0132（基线 0.0183，Δ -0.0051），未触发多样性门禁；
  - 最终决策 **`promote`**，`apply_rollout=false`，经验卡未改动。
- 过程中真实模型暴露并修复：结论 `unlocks` 返回 list/str 时大纲归一化崩溃（已统一归一为 `{"flags": [...]}` 并在下游容错）；run 6 为修复前失败运行保留记录。

### 6.3 对局试玩采集（真实模型 + 真实房间）

- 报告：`data/golden/eval/narrative_playtest_acceptance_20261224.json`（`playtest_id=1`，room 183，标题《退潮后亮起的浮标灯》，`deepseek-flash`）。
- 结果：请求 2 回合、实际推进 2 回合；检定 2 次，失败 1 次且有后果（`failed_checks_without_consequence=0`）；线索 0/8、结论 0/3、节点推进 1/5；重复行动 0、叙事重复率 0、真相/秘密泄露 0、无提前结局；`red_line_failed=[]`；全部红线门禁 ok。
- 实测证明链路可跑通：真实模型生成故事 → 真实房间注入 → 开局与逐回合行动 → 指标/门禁/报告落库与 API 可查询。

### 6.2 真实模型单卡归因

- 参考运行：suite 4 active run 8（23 条 active 经验，3 样本/用例）；消融运行 1 样本/用例。
- 报告 1：`data/golden/eval/narrative_experience_attribution_20261224.json`（`attribution_id=1`）
  - 目标卡：id 8（`style_originality`「限制模板句复现，按当前故事语境生成独立表达」）
  - 去掉该卡后（run 9）平均分 **-4.0**（`contribution_score=+4.0`），通过率 +0.167（相对候选提升）、硬门槛 -3，但 `content_fidelity -0.6`、`pacing_playtest -0.9` 显著下降 → 取消后触发 `rollback`，判定该卡为正向贡献，保留 `active`。
- 报告 2：`data/golden/eval/narrative_experience_attribution_card68_20261224.json`（`attribution_id=2`）
  - 目标卡：id 68（`narrative_craft`「失败检定不得无后果推进关键节点」）
  - 去掉该卡后（run 10）平均分 **-4.5**（`contribution_score=+4.5`），通过率 0.333→0.0（-0.333）；`content_fidelity -0.6` 显著下降 → `rollback`，判定为正贡献，保留 `active`。
- 结论：本轮真实模型归因抽检的两张卡均为显著正向贡献，`suggested_retire_ids=[]`，**未强制退役任何 active 卡**（active 维持 23 条）；退役/精简路径已由确定性单测（合成有害卡触发 `contribution<=-0.5` → `pruned` → `retired`）验证，真实数据未出现可安全移除的卡，避免为凑“精简”误删有效经验。
- 补充：归因服务支持 `target_experience_ids` 与 CLI `--target-experience-id`，可在保持整包 active 基准不变的前提下只消融指定卡。
