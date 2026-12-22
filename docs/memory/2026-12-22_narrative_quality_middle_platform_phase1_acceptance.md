# 叙事质量中台 Phase 1 验收（2026-12-22）

演进计划见 `docs/memory/2026-12-22_narrative_quality_middle_platform_evolution_plan.md`。
本轮完成最小闭环垂直切片：**完整故事 `.md` → 隔离评测上下文 → 确定性+真实模型评测 → 修改简报 → 脱敏经验卡 → 数据子中台持久化**，不改写具体故事文本、不针对单篇故事打补丁。

## 已落地

- 领域契约：`app/domain/narrative_quality_platform.py`
  - `narrative_quality.v1` 量表 7 维度：内容保真、线索去同构、NPC 具体化、SAN/结局主题化、对局节奏、文风与结构原创、叙事基础；
  - 标准章节解析（标题/梗概/开场/NPC/节点/线索/结局/GM 真相/本局角色/实际对局记录）；
  - 确定性检查：标题核心机制与真相脱节、线索长句同构、NPC 字段缺失、SAN 失败无叙事后果、结局价值选择单薄、过早汇合、开场行动重复、跨章节模板句重复；
  - 确定性脱敏模式库与 LLM 经验卡脱敏（替换故事专名/标题意象，遮蔽与原文连续 8 字以上重合片段）。
- 评测子中台：`app/application/narrative_eval_platform.py`
  - 每篇 `.md` 单独构造评测消息，不注入其它故事/历史；
  - 提示词明确黄金集只校准结构节奏，禁止复用具体意象/短语；
  - 模型失败/未配置显式标记 `failed`/`unavailable`，不静默回退 mock。
- 数据子中台：`app/application/narrative_data_platform.py` + `narrative_artifact` / `narrative_evaluation` / `narrative_experience` 表（迁移 `0030_narrative_quality_platform`）。
- 门面与 API：`app/application/narrative_platform.py`
  - `GET /api/v1/quality-platform/subplatforms`（含量表与扩展注册表）
  - `POST /api/v1/quality-platform/evaluations`
  - `GET /api/v1/quality-platform/evaluations/{id}`
  - `POST /api/v1/quality-platform/evaluations/{id}/revisions`
  - `GET /api/v1/quality-platform/artifacts/{id}`
  - `GET /api/v1/quality-platform/experiences`

## 测试

- 新增 `tests/test_narrative_quality_platform.py`（6 项）：解析、确定性检查、LLM 隔离上下文、脱敏、失败显式标注、API 评测/复评/数据血缘/经验去重。
- 全量测试（含 MySQL 迁移集成）：**1027 passed**。
- 分层检查：**11 层 / 165 模块 PASS**。

## 真实模型验收（只评测，不改写原故事）

- 输入：`docs/stories/room_170_别相信镜子.md`
- 模型：`deepseek-flash`；rubric `narrative_quality.v1`；prompt `narrative_quality_eval.v1`
- 结果：`llm.status=used`，总 token 17,508（prompt 6,481 / completion 11,027），耗时约 60.7s；总分 39，`passed=false`（符合预期，识别出 P0 问题）。
- 评测结论摘录：
  - P0 内容保真：标题/标签指向“镜子”机制，但 GM 真相/线索/结局围绕失踪者、封闭病栋与病历篡改，镜子未形成核心机制；确定性硬门槛 `fidelity.title_truth_missing_anchors` 触发，LLM `title_mechanism_unrealized` 同步确认；
  - 线索去同构：多条线索复用“最近三轮查房之间……附近留下……”长句，独立信息与验证方式不足；误导线索反证路径弱；
  - NPC/SAN/结局/节奏：NPC 只有功能标签；SAN 失败仅扣 1 点；结局为通用价值标签；4 回合推进 2 个节点；首回合行动与开场重复；模板化短语跨章节高频复用。
- 输出：15 条修改简报（story-bound，可保留当前故事具体内容供平台改写）+ 16 张脱敏经验卡（已去故事专名/情节词，2 处原文长片段重合被遮蔽），写入数据子中台。
- 证据文件：`data/golden/eval/narrative_quality_platform_room170_20261222.json`。

## 后续

- Phase 2：平台按 `revision_brief` 自动改写/复评，并接入故事生成 gate 与飞轮基线；
- Phase 3：批量导入、队列、UI 报告与更多子中台扩展。

## Phase 2 追加：自动改写与复评闭环（已落地）

- 新增 `app/application/narrative_rewrite_platform.py`：读取评测的 `revision_brief`，调用改写模型输出完整修订稿；校验原章节标题未丢失、长度未异常截断、线索数量未大幅丢失；失败显式抛错。
- 新增 `POST /api/v1/quality-platform/evaluations/{id}/rewrite`：
  - 从源评测对应的制品读取完整 `.md`；
  - 自动改写 → 新制品 → 新评测 → `previous_evaluation_id` 血缘；
  - 新评测报告附加 `revision`（改写模型、usage、change_summary、addressed_issue_codes、结构校验）。
- 飞轮聚合新增 `narrative_quality`：读取 `data/golden/eval/narrative_quality_platform*.json`，汇总样本/通过率/平均分/维度均分/硬门槛失败分布/自动改写复评关联；报告 Markdown 增加叙事质量中台小节。
- 真实模型复评验收（`deepseek-flash`，对 room170 `.md` 评测 1 自动改写后复评）：
  - 改写模型 tokens 39,208（prompt 10,373 / completion 28,835），耗时约 227.3s（含复评）；
  - 修订稿 6,385 → 11,090 字符，13 个原始章节全部保留，6 条线索保留；
  - 总分 **39 → 87**，LLM 维度分 **34.7 → 80.3**；
  - 原 P0 标题机制脱节、线索模板化、NPC 单薄、SAN 只扣点、通用结局、节奏过快全部消除对应的确定性/主要 LLM 问题；
  - 复评仍显式发现新的连续性问题（`continuity.item_handover_conflict` 等），故 `passed=false`，没有掩盖残留问题；
  - 证据：`data/golden/eval/narrative_quality_platform_room170_revision_20261222.json`。

## Phase 2 追加：故事生成 gate、数据总览与批量入口

- **叙事质量硬门槛**（`story_gate_service.narrative_quality_gates`）：
  - 将评测报告或完整 `.md` 的确定性 error 级问题纳入 `story_gate`，warning 仅保留为提示；
  - gate 输出 `no_p0_errors` 与各维度 `*_error_free`，可由 `aggregate_gates(narrative_quality=...)` 合并；
  - 生成式故事 finalize 时执行确定性 preflight，写入 `state["narrative_quality_gate"]` 与 `story.finalized` 事件；
  - `diagnose_room` 对生成式房间把叙事质量 gate 合并进 `hard_gates`；预设故事跳过。
  - 新增 `render_story_sheet_markdown` 把运行期 run_sheet 渲染为评测标准 Markdown，供 gate 只读检查。
- **数据子中台总览**：`GET /api/v1/quality-platform/summary`，返回制品/评测/通过率/平均分/复评血缘/经验卡状态分布与最新评测。
- **批量入口**：`scripts/narrative_quality_batch.py`，支持目录/多文件扫描、确定性或真实模型批量评测，以及 `--rewrite` 自动改写复评；逐文件记录结果与失败。
- 验证：聚焦测试新增 gate/summary/batch 覆盖；分层检查 11 层 / 166 模块 PASS。

## Phase 3 首轮：趋势、差异对比与经验卡生命周期治理

- **评测差异对比**：`GET /api/v1/quality-platform/evaluations/{id}/diff?against=...`
  - 对比分数、通过状态、LLM 维度分、问题新增/解决/残留、章节变化与 Markdown unified diff 预览；
  - 默认对比 `previous_evaluation_id`；无基线返回 409 `NARRATIVE_DIFF_NO_BASELINE`；可显式指定 `against`。
- **趋势视图数据**：`GET /api/v1/quality-platform/trends?limit=...`
  - 按时间正序返回评测点：分数、通过、模型、维度分、硬门槛失败、复评血缘、自动改写来源；
  - 汇总平均分、样本数、通过数、复评关联数。
  - feature 库真实数据：评测 1（39 分）→ 自动改写复评 2（87 分），delta=+48；趋势 series `average_score=63.0, samples=2, revision_linked=1`。
- **经验卡生命周期治理**：
  - 新增 `PATCH /api/v1/quality-platform/experiences/{id}`，状态机 `candidate → validated → active → retired`（支持回退/重审规则）；
  - 非法状态/非法跳转显式 409，不存在 404；
  - 迁移 `0031_narrative_experience_review_history` 新增 `review_history_json`，记录每次状态变化、备注与时间。
- 验证：全量测试 **1036 passed**；分层检查 11 层 / 166 模块 PASS。

## Phase 3 追加：持久化任务队列与子中台扩展注册

- **持久化任务队列**：
  - 新表 `narrative_quality_job`（迁移 `0032_narrative_quality_jobs`）与 `NarrativeQualityJobService / NarrativeQualityJobWorker`；
  - 支持任务类型：`evaluate`（批量评测，可 `rewrite=true` 紧接自动改写复评）、`rewrite`（对已有评测执行改写复评）；
  - 任务先落库，worker 后台认领；失败按 attempts 重试，达到上限显式 failed 并保留 last_error；
  - 进程启动时由 `NARRATIVE_QUALITY_WORKER_ENABLED` 控制启动/停止；测试环境默认关闭避免并发干扰。
  - API：`POST /api/v1/quality-platform/jobs`、`GET /api/v1/quality-platform/jobs`、`GET /api/v1/quality-platform/jobs/{id}`。
  - 真实服务队列验收：入队确定性评测 room170 `.md`，后台 worker 自动完成（job 1 → evaluation 3，score=43，experiences_stored=8）。
- **子中台扩展注册**：
  - 领域层提供 `register_subplatform / unregister_subplatform / list_subplatforms`，校验必填字段、能力数组与重复 id；
  - 后续可注册试玩分析、长线一致性、角色 Agent 质量等子中台扩展。
- 验证：全量测试 **1038 passed**；分层检查 11 层 / 167 模块 PASS。

## Phase 3 追加：叙事质量中台控制台 UI

- 新增 `app/static/quality_platform.html`，由 FastAPI 提供 `GET /quality-platform`（legacy / React 模式均可用，不受 SPA fallback 影响）。
- 页面能力：
  - 总览卡片：制品、评测次数、通过数、平均分、复评关联、脱敏经验；
  - 上传/粘贴完整 `.md`，可选真实模型评测与“评测后自动改写并复评”，走持久化任务队列并轮询任务状态；
  - 评测记录列表与详情：维度评分条、问题证据/建议、修改简报、脱敏经验、自动改写摘要；
  - Diff 与趋势：展示上一轮对比分数变化、问题新增/解决、章节变化、unified diff 预览和趋势表；
  - 经验卡治理：按 candidate 过滤、按状态机验证/生效/退回/退役（带审核备注）。
- 入口可达性：legacy 模式选择页与大厅顶栏、React 大厅顶栏均新增“质量中台”链接；legacy 与 React 前端已重新构建。
- 浏览器验收（Playwright）：`/quality-platform` 返回 200；页面加载 rubric/子中台信息、3 条评测记录、评测 #2 详情、Diff #1→#2 (+48 分，已解决 19 / 新增 6)、趋势与经验卡列表均正常渲染。

## Phase 4 首轮：已生效经验回流生成提示词与回归决策

- **经验上下文**：新增 `NarrativeExperienceService.generation_context()`：
  - 只读取 `status=active` 的脱敏经验卡；
  - 输出 `constraints`、`fingerprint`（经验集合指纹）与注入提示词文本；
  - 读取失败返回空上下文，不阻断故事生成。
- **生成侧注入**：
  - 故事 draft LLM（`StoryGeneratorService._draft_with_llm`）系统提示与 payload 注入质量约束；
  - 分层故事生成（`generate_layered_story`）把约束与 fingerprint 放入 request_extra，进入阶段缓存签名；
  - 阶段 LLM（`StoryStageLLM._prompt_payload`）把约束与提示文本带入每阶段 rules/payload；
  - 故事 LLM 审查（`StoryReviewService._llm_review_issues`）同样接收生效经验约束与 fingerprint。
- **回归评估与 promote/reject/rollback**：
  - 新增 `POST /api/v1/quality-platform/regressions`，按基线/候选评测集合聚合平均分、通过率、硬门槛失败数、维度均分与问题分布，给出 `promote / reject / rollback` 与原因；
  - 新增 `GET /api/v1/quality-platform/experiences/active-context` 查看当前生效经验注入上下文；
  - 控制台展示当前生效经验数量、fingerprint 与注入状态。
  - 真实数据验收（feature 库评测 #1→#2）：`decision=promote`，平均分 +48，全部维度均提升。
- 验证：全量测试 **1041 passed**；分层检查 11 层 / 168 模块 PASS。

## Phase 4 追加：回归驱动经验生命周期与人工校准导出

- **回归驱动自动生命周期**：`POST /api/v1/quality-platform/experiences/rollout`
  - 输入基线与候选评测集合、可选 `experience_ids`（省略时使用当前 active 经验集）与 `apply`（支持 dry-run）；
  - 依据 `promote / reject / rollback` 批量执行状态机：
    - promote：`candidate → validated → active`、`validated → active`；
    - rollback：`active → retired`、`validated → candidate`；
    - reject：只返回建议，不改变状态；
  - 每次状态变化写入 `review_history_json`（`rollout promote/rollback: <原因>`）。
  - 真实服务 dry-run 验收：评测 #1→#2 得到 `promote`，目标经验卡返回 `skipped_reason=dry_run`，未修改真实数据。
- **人工校准导出**：`GET /api/v1/quality-platform/calibration/export`
  - 支持 `limit`、`include_markdown`、`unique_titles`；
  - 导出 `narrative_calibration_export.v1`：评测分数/通过、模型、维度分、问题摘要、故事原文（可选）、人工评分占位字段（quality_score / preferred / notes / reviewer）；
  - 默认按标题取最新评测，形成跨故事校准留出集。
  - 真实 feature 数据验收：`items=1`，标题《别相信镜子》，score=43，可无原文导出，也可带 story_markdown。
- 验证：全量测试 **1043 passed**；分层检查 11 层 / 168 模块 PASS。
