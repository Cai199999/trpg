# 故事 Agent 拆分与飞轮拆分演进计划（v1，2026-12-17）

> 基线：拆分前版本已打 git tag `story-agent-v1-baseline`（提交 `dec8620`）。
> 回退方式：`git checkout story-agent-v1-baseline` 或对拆分提交执行 `git revert`。
> 目标：把“故事 Agent”明确拆成 **故事生成 Agent** 与 **对局主持 Agent**，并把原有故事飞轮拆成生成质量飞轮与交互体验飞轮；本文件为后续阶段演进的固化计划。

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

### 阶段 2（下一阶段：输出契约与配置隔离）
- 定义显式 `StoryPackage` 契约（Blueprint/场景卡/节点/线索/NPC/结局/伏笔作为只读输入交给主持 Agent）；
- 对局期动态节点/动态结局写入 session overlay，避免反向改写生成包；
- 故事生成与主持分别独立配置模型/预算/提示词版本（当前已分别使用 `story_draft_model` 与主模型/`llm_*` 预算，但需在配置层进一步显式化）；
- `story.prep` 从确定性 P0 升级为故事生成侧的 LLM 筹备助手（或明确保留确定性）。

### 阶段 3（代码职责拆分）
- 从 `GameService.start / act` 逐步抽出：
  - `TurnOrchestrator`：行动锁、行动者选择、场景路由、上下文组装；
  - `HostPlanService`：plan 阶段与工具规划去重；
  - `NarrationService`：narrate、校验、修订、视角聚焦；
  - `NodeResolutionService` / `EndingService`：节点推进与结局收束；
  - 保留 `ToolRegistry` 作为唯一工具网关。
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
