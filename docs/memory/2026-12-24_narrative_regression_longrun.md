# 叙事质量中台 Phase 4 收尾：跨故事回归长跑与留出门禁（2026-12-24）

> 跳过人工评测/校准回写阶段，直接推进演进计划的自动化回归收尾：
> 用跨故事回归集周期性复测 active 脱敏经验约束是否真的提升生成质量，
> 并用留出集门禁防止对单篇/单一回归集过拟合。

## 1. 新增能力

- **跨故事回归集**（表 `narrative_regression_suite`，迁移 `0034_narrative_regression_longrun`）
  - `narrative_regression_suite` 保存结构化新故事用例：标题、冒险设想、标签、时长、规则集、玩法模式、`split`（`regression` / `holdout`）；
  - 按名称幂等 upsert，用例更新时版本号递增；用例校验在领域层 `normalize_regression_cases`；
  - 数据驱动，不绑定具体故事专名/意象，示例集：`data/golden/narrative_regression_suite.json`。
- **回归长跑运行**（表 `narrative_regression_run`）
  - 每次运行按指定经验模式生成回归集全部用例并调用评测子中台评测：
    - `experience_mode=active`：注入当前 active 经验约束快照（fingerprint + experience_ids）；
    - `experience_mode=none`：显式传入空经验上下文，作为无经验基线；
  - 逐用例保存制品、评测 ID、分数/通过/硬门槛/LLM 状态与耗时，制品元数据记录 suite/run/case/split/经验 fingerprint 血缘；
  - 与基线运行按 `case_id` 配对（显式 `baseline_run_id` 或同回归集最近一次 completed 运行），无基线时 `decision=baseline` 建立基线；
  - 整体决策沿用 `decide_narrative_regression`，再叠加留出集门禁 `finalize_suite_regression_decision`：
    - 留出集出现 `rollback` → 最终 `rollback`（回滚保护）；
    - 整体 `promote` 但留出集分数/通过率下降或硬门槛增加 → `reject`（`overfit_blocked=true`，疑似过拟合）；
    - 留出集无回退且整体提升 → `promote`；无留出集样本时仅按回归集决策并记录原因；
  - 可选 `apply_rollout=true` 复用经验卡生命周期（`promote/rollback` 写入 `review_history`，`reject/baseline` 不改状态）。
- **周期调度与 worker**
  - `NarrativeRegressionService.scheduler_tick()`：配置 `NARRATIVE_REGRESSION_SUITE_ID` 后，按 `NARRATIVE_REGRESSION_INTERVAL_SECONDS`（默认 86400s）创建到期运行；同一回归集已有 pending/running 时不重复创建；
  - `NarrativeRegressionWorker` 在 `NARRATIVE_REGRESSION_WORKER_ENABLED=true` 时随应用启动，周期 tick + 执行 pending 运行；默认关闭，避免未经配置消耗真实模型额度；
  - 真实模型未配置（`LLM_PROVIDER=mock` 或缺 `DEEPSEEK_API_KEY`）时显式失败并写入 `last_error`，不静默回退 mock。
- **生成侧显式经验上下文**
  - `StoryGeneratorService.generate_layered_story(..., quality_experience_context=...)` 允许调用方显式提供/关闭经验约束；省略时仍读取当前 active 经验，兼容既有行为；无经验基线通过空上下文真正剥离经验注入。
- **API**（前缀 `/api/v1/quality-platform`）
  - `POST/GET /regression-suites`、`GET /regression-suites/{id}`
  - `POST/GET /regression-runs`、`GET /regression-runs/{id}`、`POST /regression-runs/{id}/execute`
- **CLI**：`scripts/narrative_regression_longrun.py`
  - `--suite-file` 创建/更新回归集；`--suite-id --experience-mode none|active [--baseline-run-id] --execute` 入队并执行；`--tick` 单次调度检查；`--out-report` 输出 JSON。

## 2. 测试

- 新增 `tests/test_narrative_regression_longrun.py`（8 项）：回归集校验/API/版本、无经验基线→配对评测 promote、留出集回退门禁、过拟合阻断（领域单测 + 服务级回滚保护）、经验卡 promote/rollback 审计、调度周期与 worker、mock 环境显式失败、分层生成显式上下文覆盖。
- 新增渲染/提示词契约回归测试（2 项）：NPC 同义字段分列渲染、结论别名字段回填 `text`、outline 提示词要求结论非空 `text`。
- 全量测试结果：`python -m pytest -q` → **1056 passed, 5 warnings**（179.86s）；`scripts/layers.py check` PASS（11 层 / 170 模块全部归属）。

## 3. 真实模型验收（首轮，修复前）

- **验收环境**：`DATABASE_URL=sqlite:///./data/trpg_feature_e2e.db`；`LLM_PROVIDER=openai_compatible`，生成与评测模型均为 `deepseek-flash`（`llm_status=used`，未回退 mock）。
- **回归集 v1**：suite 1「跨故事叙事质量回归集 v1」，2 条全新结构设定：
  - `reg_tide_lantern`（regression）《退潮后亮起的浮标灯》
  - `holdout_clockmaker_floor`（holdout）《停摆钟表铺的第十三层》
- **基线（run 1，`experience_mode=none`）**：`data/golden/eval/narrative_regression_baseline_20261224.json`
  - `reg_tide_lantern` 81 分失败（`san.missing_trigger_and_consequence`）；`holdout_clockmaker_floor` 77 分失败（`style.boilerplate_repetition`、`san.missing_mechanic`）；平均 79.0、通过率 0%、硬门槛失败 2。
- **候选（run 2，`experience_mode=active`，23 条 active 经验，fingerprint `594ee5d5cfb7e9ea`）**：`data/golden/eval/narrative_regression_active_20261224.json`
  - `reg_tide_lantern` 86 分失败（`structure.empty_conclusions`）；`holdout_clockmaker_floor` 89 分通过；平均 87.5（+8.5）、通过率 50%、硬门槛失败 1。
  - 分集：holdout `promote`；regression `rollback`（`content_fidelity` -0.5、`npc_specificity` -1.0）。
  - 最终决策 **`rollback`**（维度分下降 `npc_specificity(-0.5)`）；`apply_rollout=false`，经验卡状态未改动。
- **暴露问题**：结论渲染只读取 `text/summary`，模型实际输出 `statement`/`claim`/`title` 等别名导致结论正文为空；NPC 档案把 `motivation/goal/desire` 合并到同一「动机」、把 `hidden_identity` 拼入「隐瞒」，造成字段重复/错位。

## 4. 验收后修复与复测

- **修复**：
  - `story_stage_llm_service.py`：outline 提示词与阶段指令明确每条结论必须写非空 `text`，并列出结论字段白名单。
  - `story_graph._normalize_generated_conclusions`：结论缺 `text` 时按 `summary/statement/claim/description/content/title` 顺序回填，使运行期结论账本与评测渲染一致。
  - `narrative_quality_platform.render_story_sheet_markdown`：结论渲染兼容上述别名字段。
  - `format_npc_profile_text`：`motivation`/`goal` 按优先级只渲染一次；`desire` 单列「欲望」；`secret` 与 `hidden_identity` 分列「隐瞒 / 隐藏身份」；`means` 与 `pressure` 分列「手段 / 压力」。
- **回归集 v3 复测**（suite 3「跨故事叙事质量回归集 v3」，同一 2 条用例）：
  - 基线 run 4（none，`data/golden/eval/narrative_regression_baseline_v3_20261224.json`）：
    - `reg_tide_lantern`：80 分，`passed=true`，无硬门槛失败；
    - `holdout_clockmaker_floor`：84 分，`passed=false`，硬门槛 `style.boilerplate_placeholder_list`、`san.mechanic_absent`；
    - 平均 82.0，通过率 50%，硬门槛失败 1；决策 `baseline`。
  - 候选 run 5（active，23 条经验，fingerprint `594ee5d5cfb7e9ea`，`data/golden/eval/narrative_regression_active_v3_20261224.json`）：
    - `reg_tide_lantern`：86 分，`passed=true`，无硬门槛失败；
    - `holdout_clockmaker_floor`：92 分，`passed=true`，无硬门槛失败；
    - 平均 89.0（+7.0），通过率 100%（+50pp），硬门槛失败 0（-1）；各维度均未回退（`clue_diversity` +0.75、`san_endings` +1.5、`content_fidelity` +0.5、`narrative_craft` +0.25、`npc_specificity` +0.25、`style_originality` +0.25、`pacing_playtest` 0）；
    - 分集：regression `promote`（+6.0）、holdout `promote`（+8.0、通过率 +100pp、硬门槛 -1）；最终决策 **`promote`**，`overfit_blocked=false`；`apply_rollout=false`，23 条 active 经验卡状态未改动。
- **结论**：修复后结论正文完整渲染，空结论问题消失；真实模型下 active 经验约束在 regression 与 holdout 两集均通过并获 `promote`，留出门禁与维度回退保护全程生效。
