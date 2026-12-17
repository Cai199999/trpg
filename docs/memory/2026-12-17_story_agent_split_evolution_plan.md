# 故事 Agent 拆分与飞轮拆分演进计划（v1，2026-12-17）

> 基线：拆分前版本已打 git tag `story-agent-v1-baseline`（提交 `dec8620`）。
> 回退方式：`git checkout story-agent-v1-baseline` 或对拆分提交执行 `git revert`。
> 目标：把“故事 Agent”明确拆成 **故事生成 Agent** 与 **对局主持 Agent**，并把原有故事飞轮拆成生成质量飞轮与交互体验飞轮；本文件为后续阶段演进的固化计划。
> 当前阶段 3 首轮已落地；最新总交接与后续计划（v6）见 `docs/memory/2026-12-17_followup_evolution_plan_v6_and_handoff.md`。

## 一、职责边界

### 1. 故事生成 Agent（Story Generation Agent，L4）
- 负责：开局前的故事生产。
  - `story_brief`、故事 Blueprint、世界事实、角色档案与弧光、场景卡、关键节点/链接、线索、NPC、结局与保底结局、伏笔/时间锚；
  - 分层 LLM 六阶段、滚动规划、生成后审查、阶段缓存与异步预取；
  - 输出结构化 `StoryPackage`（当前以 `story_brief` / `run_sheet_json` 落库）。
- 不负责：
  - 开局后每回合规划/叙事；
  - 对局工具调用与规则裁决；
  - 玩家实时交互、暗线线程与多人轮转。
- 登记：`story.generator`（hybrid，LLM draft + 确定性结构生成）；`story.prep`（当前确定性 P0，后续可接入 LLM，仅属于生成侧）。
- 飞轮：`story_agent`（`scope=story_generation`）。

### 2. 对局主持 Agent（Host / KP Agent，L5）
- 负责：开局后的实时主持。
  - `GameService.start / act` 的 plan + narrate 两阶段；
  - 规则/角色/当前节点/线索/NPC/世界状态/暗线边界上下文组装；
  - 工具规划与叙事生成、校验/修订、节点与结局收束；
  - 失败前进、引导/重规划、世界时钟、多人轮转与知识隔离。
- 不负责：
  - 开局前生成 Blueprint/节点/线索/结局；
  - 直接修改规则数值或取代规则引擎裁决。
- 登记：`gm.coc` / `gm.dnd` / `gm.custom`（LLM）；`gm.assist` 是真人主持的独立 AI 辅助 Agent。
- 飞轮：`host_agent`（`scope=host_interaction`）；`gm.assist` 仍使用独立 `kp_agent` 子飞轮。

### 3. 兼容边界
- 数据库字段 `story_injection` 保留旧值 `story_agent`，含义是“提交给 AI 主持 Agent（开局后可见）”，不立即改枚举以避免迁移破坏；
- 既有反馈 `target_id=agent:kp_agent:*` 等保持兼容；
- 四档 `v4_story_*` 旧基线与 `hard_flywheel_passed` 继续保留，作为历史与综合兼容视图。

## 二、飞轮拆分（v1 已落地）

### 1. 故事生成 Agent 飞轮（`story_agent`）
- 只评估开局前生成质量，指标族：
  - 结构深度：`story_depth_profile_complete_rate`、`story_event_graph_orphans`、`story_desire_conflict_coverage`、`story_scene_plan_coverage`；
  - 规划：`story_planning_consistency_ok`、`story_planning_consistency_errors`；
  - 生成审查：`story_review_ok`、`story_review_error_count`、`story_review_warning_count`、`story_review_revision_count`；
  - 伏笔：`foreshadowing_total/paid/overdue/unresolved_rate`；
  - 叙事结构：`narrative_misleading_clues`、`narrative_npc_relation_edges`、`narrative_ending_theme_axis_count`。
- 硬门槛：规划一致性未通过 / 事件图 orphan / 生成审查 error / `story_review ok=false`。
- 不混入：完成率、工具失败、协同、RAG、延迟等对局指标。
- 基线：`data/golden/flywheel/agent_story.json`（首版由当前四档真实 `v4_story_*` 基线派生，8 房间，`deepseek-flash`）。

### 2. 对局主持 Agent 飞轮（`host_agent`）
- 只评估开局后交互体验，指标族：
  - 结果：完成率、结局率、回合/额外回合；
  - 知识交互：必需事实召回、线索来源可见性、核心线索获取、结论形成、证据独立性、推理命中；
  - 安全契约：秘密/暗线/节点/结局/DM 泄露、errors、矛盾、校验拦截、工具失败、效果账本缺口；
  - 引导：引导耗尽、重规划、plan 重试、校验 flagged；
  - 协同：提问回答、GM 辅助采纳、AI 玩家协同/反馈；
  - 效率：RAG 使用率、行动延迟。
- 硬门槛：`leaks_total=0`、`errors=0`、`checks_missing_state=0`、`unlinked_effects=0`。
- 不混入：生成审查、结构深度、规划一致性等开局前指标。
- 基线：`data/golden/flywheel/agent_host.json`（首版同源派生，8 房间，`deepseek-flash`）。

### 3. 代码与工具
- `app/domain/story_flywheel.py`：
  - `AGENT_FLYWHEEL_SCOPES`：两个作用域的指标族/权重/基线路径；
  - `story_generation_flywheel` / `host_interaction_flywheel` / `split_flywheel_metrics`；
  - 分作用域硬门槛、基线比较、晋升判断（`story_agent` / `host_agent`）。
- `app/application/flywheel_service.py`：
  - `summarize_room` / `aggregate` 输出 `flywheel_split`；
  - `agent_flywheels` 增加 `story_agent` / `host_agent` 记分卡（保留旧 `kp_agent` / `ai_player_agent` / `character_agent`）；
  - 报告 Markdown 增加“拆分飞轮”小节。
- `scripts/story_agent_split_baseline.py`：从四档真实基线派生两条拆分基线；
- `scripts/flywheel_ci.py`：默认校验列表加入 `agent_story.json` / `agent_host.json`；
- `app/application/agent_registry.py`：增加 `flywheel_scope` 字段，明确 `story.generator`→`story_agent`、`gm.*`→`host_agent`、`gm.assist`→`kp_agent`。

## 三、分阶段演进路线

### 阶段 1（已完成，v1）
- 职责与命名边界：注册表、文档、前端文案（主持 Agent / 故事生成 Agent，保留旧枚举兼容）；
- 飞轮拆分：指标族、硬门槛、基线比较、晋升、报告、CI；
- 首版拆分基线：`agent_story.json` / `agent_host.json`；
- 回归测试：拆分边界、指标隔离、基线就绪；
- 基线与回退：git tag `story-agent-v1-baseline` 保留拆分前版本。

### 阶段 2（已完成，2026-12-17）
- **StoryPackage v1 只读契约（`app/domain/story_package.py`）**：
  - 固定 `schema_version=story_package.v1`、`readonly=true`、`package_id`、`canonical_hash`；
  - 包含 Blueprint、场景卡、正史节点、线索、NPC、结局、伏笔、世界事实、故事确认稿等；
  - `build_story_package` 从正史 `run_sheet` 投影并自动剔除运行期 dynamic/recovery 节点与 generated 结局；
  - `host_story_package_view` 给主持 Agent 的紧凑只读视图；`ContextService` 注入 context，`_render_story_package` 渲染为系统提示段，`_user_context` 去重；
- **Session Overlay（`app/domain/session_overlay.py`）**：
  - 对局期 `dynamic_nodes` / `recovery_nodes` / `links` / `generated_endings` 写入 `state["session_overlay"]`，不再 `update_run_sheet`；
  - `effective_run_sheet(run_sheet, state)` 合并正史包与覆盖层，供主持/上下文/工具/节点结算读取；
  - 覆盖 ToolRegistry 动态节点/恢复节点/生成结局、GameService 拒绝恢复、工具上下文、会话视图、自动节点兜底与上下文构建；生成包 `run_sheet` 保持只读且蓝图漂移检查不受影响；
- **配置隔离**：
  - 新增显式配置：`story_generation_model` / `story_generation_prompt_version`、`host_agent_model` / `host_agent_prompt_version`、`story_prep_llm_enabled` / `story_prep_model` / `story_prep_max_tokens`（`.env.example` 同步）；
  - `StoryGeneratorService` 解析生成模型优先 `story_generation_model`；`OpenAICompatibleClient._model_for_phase` 主持阶段回退 `host_agent_model`，story_prep 使用 `story_prep_model`；
  - `flywheel_service.experiment_metadata` 记录生成/主持模型与提示词版本；
- **故事筹备助手升级**：
  - `story.prep` 升为 `hybrid`（真实模型启用；mock/失败显式回退 `deterministic` / `story_prep_fallback`）；
  - 独立 `story_prep` 精简系统提示与独立最大 token 预算，输出筹备回复，不改写对局/直接发布房间；
- **验收**：
  - `scripts/story_agent_stage2_acceptance.py` 真实 `deepseek-flash` 通过（`data/golden/eval/story_agent_stage2_acceptance_20261217.json`）：
    - 筹备房间 96：`source=llm_story_prep`，给出海蚀洞/退潮时间锚/线索联动建议；
    - 主持房间 97：`StoryPackage v1` 只读包（Blueprint/6 节点/6 线索/1 NPC/5 结局/6 场景卡），真实模型开局与行动叙事正常；
  - 新增 `tests/test_story_agent_stage2.py` 覆盖契约、只读/覆盖层隔离、配置隔离、筹备 LLM 路径/降级、生成模型选择；动态节点/恢复节点测试已切换为覆盖层断言。

### 阶段 3（进行中，2026-12-17 首轮）
- 已拆出并接入（GameService 保留薄委托方法，事件/快照/API 行为不变）：
  - `app/application/host_plan_service.py`：规划重试判断/提示、同回合公开与暗骰去重、跨角色检定卡查找；
  - `app/application/turn_orchestrator.py`：意图预分类/缓存/LLM hint 合并、行动者与角色卡选择；
  - `app/application/narration_service.py`：失败线索禁用词、已知线索保护、已知短语归一、末尾提示拆分、正文裁剪、动作相似度；
  - `app/application/node_resolution_service.py`：本轮检定与当前节点相关性、resolve_node 合法性校验、LLM 漏调时确定性自动推进、偏离检测。
- 仍在 `GameService` 中：`start/act` 事务与编排主循环、上下文/快照/结算协调、引导与拒绝恢复流程、结局/多人协同串联；后续继续按阶段 3 拆出更完整的 `TurnOrchestrator` / `NarrationService` 编排层。
- 每拆一块保持事件、快照、API 与测试行为不变。

### 阶段 4（反馈与基线升级）
- 新对局主持反馈目标可逐步迁移到 `agent:host_agent`（保留 `kp_agent` 兼容别名）；
- 拆分飞轮正式替代旧四档综合报告中的混合部分，旧 `v4_story_*` 保留为历史归档；
- 对生成侧与主持侧分别运行真实模型基线刷新与 CI 晋升/回滚。

## 四、基线与回退操作

- 拆分前基线 tag：`story-agent-v1-baseline`（`dec8620`）。
- 拆分首版提交后 tag：`story-agent-split-v1`。
- 回退：
  ```bash
  git checkout story-agent-v1-baseline
  # 或
  git revert <拆分提交>
  ```
- 基线校验：
  ```bash
  .venv/bin/python scripts/flywheel_ci.py
  .venv/bin/python scripts/story_agent_split_baseline.py --dry-run
  ```
