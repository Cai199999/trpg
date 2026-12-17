# 2026-12-17 trpg-agent 平台图谱、能力摘要与后续演进交接

> 定位：后续对话的**总入口交接文档**。先读本文件获得全局图谱与摘要；
> 需要细节时再按文末索引按需读取对应文档。
> 当前基线：已完成 P0–P3，并推进 P4（CoC 打磨主线）；P4-1 AI 辅助 KP、P4-2 多人/分头暗线隔离、P4-3 花幸运/推骰/简化回合制战斗/重伤濒死链/疯狂持续与恢复均已真实模型验收。
> 回归状态：全量测试 **948 passed**；分层检查 **PASS**（11 层 / 147 app 模块 / 0 未归属）。
> 故事 Agent 拆分首版：见 `docs/memory/2026-12-17_story_agent_split_evolution_plan.md`（拆分前基线 tag `story-agent-v1-baseline`）。

## 一、当前平台一句话摘要

`trpg-agent` 是一个**多人协作 TRPG 主持与故事生成平台**：支持 CoC 7e、DnD 5e 与自定义规则，
既能跑预设模组，也能按标签/前提生成新故事；运行期由规则引擎负责确定性状态与检定，
由故事生成 Agent / 对局主持 Agent（KP/DM/GM）/ KP 辅助 / AI 同伴 / 角色 Agent 负责生成、主持与协同，并用事件账本、回合快照、
反馈与飞轮基线形成“评测—归因—优化—晋升”闭环。

明确边界：当前只做**单局/单房间**，**不做跨局记忆、跨会话战役、多局继承**。

## 二、平台分层图谱（11 层）

来源：`docs/architecture/PLATFORM_LAYERS.md` / `docs/architecture/layers.json`。

```mermaid
flowchart TD
  L10["L10 客户端呈现与交互<br/>静态前端 / WS 事件流"]
  L1["L1 入口、接口与账号<br/>FastAPI / 认证 / 档案 / 多模式入口"]
  L2["L2 大厅、房间与席位<br/>建房/加入/席位/角色库/仓库/地图"]
  L3["L3 规则、检定与角色卡<br/>CoC / DnD / custom_d100 / 检定/骰子"]
  L4["L4 故事准备与内容包<br/>预设模组 / 生成器 / Blueprint / 深度/规划/审查"]
  L5["L5 对局编排、Agent 与工具<br/>start/act / 上下文 / 规划叙事 / 工具网关 / 各 Agent"]
  L6["L6 节点路由与结局<br/>关键节点 / 条件 / 线索 / 结局可达性"]
  L7["L7 意图、引导与重规划<br/>意图分类 / 五级引导 / recovery node"]
  L8["L8 观测、诊断与评测<br/>事件/快照/反馈/诊断/评估/飞轮基线"]
  L9["L9 持久化、迁移与运行时<br/>SQLAlchemy / Alembic / 配置 / 启动"]
  L11(["L11 质量、治理与可检测性<br/>层注册表 / 模块归属 / 测试与验收"])

  L10 --> L1
  L1 --> L2
  L2 --> L3
  L2 --> L4
  L3 --> L5
  L4 --> L5
  L5 --> L6
  L5 --> L7
  L5 --> L8
  L6 --> L8
  L7 --> L8
  L1 --> L9
  L5 --> L9
  L8 --> L9
  L11 -.校验/度量.-> L1
  L11 -.校验/度量.-> L5
  L11 -.校验/度量.-> L8
```

端到端主链路：**L10 客户端 → L1 入口 → L2 大厅 → L3 规则 / L4 故事 → L5 编排 →
L6 节点 / L7 引导 → L8 观测 → L9 持久化**；L11 负责跨层治理与回归。

## 三、功能能力图谱

```mermaid
flowchart LR
  subgraph A["接入与内容准备"]
    A1["账号/档案/多模式入口"]
    A2["大厅/房间/席位/准备"]
    A3["预设内容包与模组"]
    A4["生成式故事 Blueprint"]
  end
  subgraph B["规则与角色"]
    B1["CoC7e / DnD5e / custom_d100"]
    B2["检定/骰子/四态/疯狂"]
    B3["角色卡/角色库/仓库/背包/物品容器"]
  end
  subgraph C["对局核心"]
    C1["start/act 主循环"]
    C2["Context / RAG / Memory / 词条高亮"]
    C3["规划/叙事/校验/失败前进"]
    C4["节点/线索/结论/结局"]
    C5["意图/提示/重规划/恢复节点"]
  end
  subgraph D["Agent 协同"]
    D1["故事生成 Agent / 对局主持 Agent / KP 辅助"]
    D2["AIDirectorAgent 调度"]
    D3["AI 玩家 Agent：只提议"]
    D4["角色 Agent / 道具 Agent / A2A"]
    D5["story_injection 知识边界开关"]
  end
  subgraph E["质量闭环"]
    E1["事件账本 / 回合快照 / 埋点"]
    E2["反馈 👍/👎 与 Agent 归因"]
    E3["Story Eval / Gates / Judge"]
    E4["四档飞轮 + Agent 子飞轮基线"]
  end

  A1 --> A2 --> B1
  A2 --> A3 --> C1
  A2 --> A4 --> C1
  B1 --> C1
  B2 --> C1
  B3 --> C1
  C1 --> C2 --> C3
  C3 --> C4 --> C5
  C1 --> D1
  D2 --> D3
  D4 --> C1
  D5 --> D1
  C3 --> E1 --> E3
  E1 --> E4
  E2 --> E4
  E3 --> E4
```

## 四、11 层职责与关键模块

| 层 | 名称 | 核心职责 | 关键模块/资源 |
| --- | --- | --- | --- |
| L1 | 入口、接口与账号 | 登录、账号/档案、HTTP/WS 契约、三模式入口反代 | `app/main.py`、`app/portal.py`、`app/api/*`、`auth_service.py`、`profile_service.py` |
| L2 | 大厅、房间与席位 | 匹配、建房、加入、席位、角色库、仓库、地图 | `lobby_service.py`、`room_service.py`、`character_service.py`、`warehouse_service.py`、`map_service.py` |
| L3 | 规则、检定与角色卡 | CoC/DnD/自定义规则、骰子、检定四态、技能、疯狂 | `app/rulesets/*`、`domain/rulesets/*`、`coc_skills.py`、`coc_intents.py`、`coc_madness.py` |
| L4 | 故事准备与内容包 | 预设/生成故事、标签、Blueprint、深度结构、滚动规划、审查、长文 | `story_generator_service.py`、`story_blueprint_service.py`、`story_pipeline_service.py`、`story_stage_llm_service.py`、`story_review_service.py`、`story_longform_service.py`、`domain/story_blueprint.py`、`story_depth.py`、`story_planning.py`、`story_foreshadow.py` |
| L5 | 对局编排、Agent 与工具 | start/act、上下文、记忆/RAG、规划/叙事、守秘人契约、工具网关、Agent、暗线任务 | `game_service.py`、`context_service.py`、`keeper_policy.py`、`memory_service.py`、`retrieval_service.py`、`secret_thread_service.py`、`ai_player_service.py`、`ai_director_agent.py`、`character_agent_service.py`、`item_agent_service.py`、`trait_service.py`、`tools/registry.py` |
| L6 | 节点路由与结局 | 关键节点、条件/关键词/四态分支、线索/flags、结局选择与可达性 | `domain/story_graph.py`、`reachability_service.py` |
| L7 | 意图、引导与重规划 | 规则意图分类、五级引导、卡关耗尽、recovery node | `intent_classifier*.py`、`guide_policy.py`、`replan_service.py`、`narration_pacing.py`、`narrative_signals.py`、`choice_options.py` |
| L8 | 观测、诊断与评测 | 事件回放、埋点、反馈、快照、诊断、E2E、Judge、飞轮 | `analytics_service.py`、`debug_snapshot.py`、`diagnosis_service.py`、`eval_service.py`、`flywheel_service.py`、`story_eval_service.py`、`story_gate_service.py`、`story_judge_service.py`、`domain/story_flywheel.py` |
| L9 | 持久化、迁移与运行时 | SQLAlchemy 模型/仓储/事务、Alembic、配置、启动 | `app/config.py`、`infrastructure/db/*`、`migrations/*`、`scripts/dev_up.py` |
| L10 | 客户端呈现与交互 | 大厅/房间/角色/地图/骰子/笔记本前端与计时 | `app/static/*` |
| L11 | 质量、治理与可检测性 | 层注册表、模块归属、简图同步、量化状态、pytest/E2E | `platform_layers.py`、`scripts/layers.py`、`tests/test_layers.py` |

## 五、核心功能摘要

### 1. 接入、房间与多人
- 单进程全模式开发与三模式独立部署：`coc / dnd / custom`；
- 大厅匹配、建房、加入、准备、开始、暂停/恢复/结束；
- 房主可添加/移除/更换 AI 同伴席位；AI 同伴只提议，不占人类行动轮次；
- 支持角色卡、预制卡、角色库、跨房间仓库/背包与局内物品容器。

### 2. 规则与确定性状态
- 规则集：`coc7e`、`dnd5e_srd`、`custom_d100`；
- 检定/骰子/效果/特质/疯狂/失败前进（CoC 失败带时间与压力代价）；
- 所有数值与状态变化落事件账本（`events`）并可回放；
- 关键实体：线索、结论、flags、关键节点、结局、NPC、道具、时钟。

### 3. 故事准备与生成
- 预设模组：`the_sleepless_castle`（黑鸦堡的雨夜，完整预设）、
  `the_thirteenth_bell`、`the_grey_stone_oath`、`lighthouse_30` 等；
- 生成式故事：标签驱动 + 前提输入，支持 `story_source=generated`；
- 六阶段 Blueprint + `story_depth`（主题/世界事实/角色档案与弧光/事件图/欲望冲突/幕序列/场景简报/伏笔）、
  `story_planning`（指南针+视野滚动、Fabula/Syuzhet、一致性检查）、
  `story_review`（确定性审查、9 维 rubric、分段质量、有界修订、核心快照保护）；
- 分层 LLM 六阶段可开关（默认关闭），长文格式化与动态节点/兜底结局已支持。

### 4. 对局主循环与上下文
- `GameService.start / act`：规划 → 叙事 → 校验 → 工具执行 → 状态回写 → 事件落库；
- 上下文分层：结构化状态块 + 最近消息 + 摘要/亮点 + RAG 检索 + 世界书；
- 守秘人原则、叙事校验、语义审查（可选）、失败前进、暗线线程、世界时钟；
- 意图分类、五级引导、卡关耗尽、重规划与 recovery node；
- 回合快照（`turn_snapshot`）记录输入、意图、工具链、叙事、账本审计等。

### 5. Agent 体系与知识边界
- **故事生成 Agent（`story.generator`，L4）**：只负责开局前故事生成（draft、Blueprint、场景卡、节点、线索、NPC、结局、伏笔、阶段缓存/预取）；不参与开局后主持或对局工具调用。`story.prep` 属生成侧筹备助手（当前确定性 P0）。
- **对局主持 Agent（`gm.coc` / `gm.dnd` / `gm.custom`，L5）**：负责开局后 `start/act`、plan+narrate、上下文/记忆/RAG、工具规划与叙事、校验/修订、节点/结局收束、多人轮转与知识隔离。
- **KP 辅助 Agent（`gm.assist`）**：真人 KP 的独立 AI 顾问（P4-1 已真实模型化，失败显式降级），不参与生成故事，也不是主持主循环。
- **飞轮拆分**：故事生成 Agent 使用生成质量飞轮 `story_agent`（`agent_story.json`），对局主持 Agent 使用交互体验飞轮 `host_agent`（`agent_host.json`）；旧四档 `v4_story_*` 与 `kp_agent` / `ai_player_agent` / `character_agent` 保留兼容。
- **`AIDirectorAgent`（已有，不重造）**：
  - 负责 AI 同伴开局自我介绍顺序、叙事/讨论区发言调度；
  - 只读公开桌面与角色公开档案，不传递暗线/秘密；
  - 后续子 Agent 编排在其上扩展，保持公开信息调度与知识隔离。
- **AI 玩家 Agent（`AIPlayerService`）**：只提出提议，不直接执行；房主 accept/reject 后才推进；
- **角色 Agent / 道具 Agent / A2A**：建卡辅助、道具结算、跨 Agent 协议消息；
- **知识边界**：
  - `gm_truth` 是 KP 真相，不是角色已知；
  - 秘密/暗线/钩子按角色可见性过滤；
  - `story_injection` 已存在 `none / kp / story_agent` 三种模式与默认策略
    （retained 默认不注入；人类 KP 默认 `kp`；AI 主持默认 `story_agent`）；
  - 后续演进复用同一开关做全链路审计，不新建第二套注入开关。

### 6. 评测、反馈与飞轮
- `story_eval` / `story_gates` / `story_judge`（含盲评校准）；
- 四档飞轮：`story_30 / story_45 / story_60 / story_long` 独立阈值；
- Agent 子飞轮：`kp_agent / ai_player_agent / character_agent` 独立记分卡与晋升；
- 每条 Agent 消息右下角 👍/👎，写入 `Feedback`（`target_id=agent:<type>:<message_id>`）；
- 失败归因分类：knowledge / structure / foreshadowing / collaboration / content。

## 六、当前验证资产（真实模型基线已固化）

### 1. 四档故事基线（`data/golden/flywheel/`）
| 档位 | 文件 | 样本 | 完成率 | 泄露 | 晋升 |
| --- | --- | --- | --- | --- | --- |
| `story_30` | `v4_story_30.json/.md` | 3 房间 | 100% | 0 | promote，score 1.0 |
| `story_45` | `v4_story_45.json/.md` | 2 房间 | 100% | 0 | promote，score 1.0 |
| `story_60` | `v4_story_60.json/.md` | 2 房间 | 100% | 0 | promote，score 1.0 |
| `story_long` | `v4_story_long.json/.md` | 1 房间 | 100% | 0 | promote，score 1.0 |

### 2. Agent 子飞轮基线
- `agent_story.json`：故事生成 Agent 首版飞轮基线（由四档 8 个真实房间生成侧指标派生，`score_avg=0.853`）；
- `agent_host.json`：对局主持 Agent 首版飞轮基线（同源交互侧指标派生，`score_avg=0.965`）；
- `agent_kp.json`：四档 8 个真实房间切分，`score_avg=1.0`，召回/可见性 1.0，泄露 0；
- `agent_ai_player.json`：1 个含 AI 同伴的新房间，5 条提议（3 接受 / 2 跳过），
  `acceptance_rate=0.6`、`resolution_rate=1.0`、`score_avg=0.825`。
- 拆分飞轮基线校验入口：`scripts/flywheel_ci.py`（默认包含 `agent_story.json` / `agent_host.json`）；派生脚本：`scripts/story_agent_split_baseline.py`。

### 3. 基线/验收脚本
- `scripts/story_tier_baseline.py`：四档新库新房间真实基线、同档比较/晋升更新；
- `scripts/agent_flywheel_baseline.py`：KP / AI 玩家 Agent 独立基线；
- `scripts/story_flywheel.py`：单房间报告与档位基线比较；
- `scripts/flywheel_baseline.py`：场景飞轮基线；
- `scripts/layers.py check`：11 层归属与简图同步检查；
- 验收记录：`docs/memory/2026-12-17_story_flywheel_p0_baseline_acceptance.md`。

### 4. P1 新增验收资产
- 真实模型验收脚本：`scripts/p1_quality_acceptance.py`；
- 验收产物：`data/golden/eval/p1_quality_acceptance_20261217.json`；
- 验收记录：`docs/memory/2026-12-17_p1_feedback_collab_quality_acceptance.md`；
- P1 已完成：反馈原因标签/备注、协同事件采样、8 条生成质量缺口与真实 LLM 评审复测。
- P2 已完成：LLM 评审闭环、阶段缓存、异步预生成、默认策略、实验管理与 outline 模型输出强化；长档 90 分钟新房间已补跑观察；验收记录 `docs/memory/2026-12-17_p2_evolution_acceptance.md`。
- P3 首轮已完成：CI 定时飞轮入口、Redis 缓存后端抽象、RAG 提示段 + 行动回声过滤 + 关键词/短语与 embedding 语义混合使用判定（默认延迟补齐，真实 45 分钟 59.6%，词面 14 + 语义 14）、只读数据资产导出（含事件/协同摘要）；验收记录 `docs/memory/2026-12-17_p3_engineering_acceptance.md`。
- P4 已启动：P4-1 AI 辅助 KP 已真实模型化；P4-2 CoC 多人（人类 KP+2玩家+AI 辅助 / AI 主持+2玩家+AI 同伴 / 分头场景与暗线隔离）真实验收通过；CoC 全面统一 KP 称呼；验收记录 `docs/memory/2026-12-17_p4_coc_polish_acceptance.md`。
- P4-3 规则补齐：花幸运、推骰、简化回合制战斗、重伤/濒死/急救链、疯狂世界时钟到期与精神分析恢复均已实现并真实验收通过。
- Stage 2 故事 Agent 拆分：StoryPackage v1 只读契约、session overlay、生成/主持配置隔离、故事筹备 LLM 助手已完成并通过真实模型验收；验收产物 `data/golden/eval/story_agent_stage2_acceptance_20261217.json`。

### 5. 已知缺口/基线特征
- 自动对局均选择可用首条终局路线（本批为 `ending_escape`），未显式形成结论，
  `conclusion_formation_rate=0`；
- 四档都有伏笔超期 warning；60/长档存在生成审查 warning；
- KP 的 GM 辅助与真人反馈样本尚未采集（基线如实为 `null`）；
- AI 玩家角色一致性人工/LLM 诊断尚未采集；
- 前端缺自动化 UI 回归；本地默认 SQLite 单写者，多人真实模型长跑前需切 MySQL 或限制单房间；
- 已完成故事 Agent 拆分首版（职责/命名/飞轮/基线拆分）与 Stage 2（StoryPackage v1、session overlay、生成/主持配置隔离、故事筹备 LLM 助手）；Stage 3 首轮已拆出 `HostPlanService` / `TurnOrchestrator` / `NarrationService` / `NodeResolutionService` 并由 `GameService` 薄委托，详见 `docs/memory/2026-12-17_story_agent_split_evolution_plan.md`；`GameService.start/act` 主循环、快照/结算协调与引导/恢复流程仍待进一步拆分。

## 七、后续演进计划

计划主文档：`docs/memory/2026-12-16_followup_evolution_plan_v5.md`。
P0 已完成并固化，后续按 P1 → P2 推进。

### P1：反馈与协同采集深化（已完成，2026-12-17）
1. **反馈入口增强（P1-1）**
   - 👍/👎 点击后可选原因标签：`跳戏 / 重复 / 解释腔 / 事实错误 / 节奏太快或太慢 / NPC 不一致 / AI 越权 / 有帮助`；
   - 支持一句话备注；保持气泡右下角紧凑样式，不破坏点击记笔记；
   - 复用 `Feedback` / `target_id=agent:<type>:<message_id>`，优先不改表结构；
   - 验收：KP / AI 玩家 / 角色 Agent 反馈可按原因聚合。
2. **协同事件采样补齐（P1-2）**
   - 采集真人 GM 修改 `story_brief`/批准草稿及后续采用；
   - 玩家拒绝/采纳 AI 提议后的下一回合结果；
   - 玩家纠偏/编辑、失败/重试/恢复回合；
   - `ask_player` 回答率、终局等待信息/代价响应；
   - 多人轮转与 AI 同伴不抢话/不代答违规计数；
   - 接入 `summarize_collaboration` / `report_markdown`，补充 KP/AI 玩家独立奖惩规则。

### P1：消化真实 LLM 评审 8 条问题（已完成）
1. NPC 差异化：两张 NPC 卡欲望/恐惧/弱点/口癖/句式不同，限制同场景相同回避句式；
2. 反派实体化：幕后人物进入 `npcs` 或明确 `antagonist`，带目标/手段/声音/压力；
3. 主角 stakes：`protagonist_profile` 强制个人代价/恐惧/关系绑定并进入场景简报；
4. 关键道具来源：`key_items` 有 `key_item_provenance` 或纳入伏笔 setup；
5. 物品归属/获取路径：角色物品与节点道具来源不混用，`required_facts` 明确持有/获得；
6. reveal 前必须有 setup：`foreshadowing_plan` 的 reveal 前需同 id 的 plant/advance，否则审查 error；
7. 时间锚一致性：多夜/多时段生成 `timeline_anchors`，数字时间/日期进入确定性校验；
8. 单幕信息密度：限制单节点 `required_facts` + `foreshadow_ops` 总量，超出 warning 或拆分场景。

验收：真实模型新房间生成 + 真实 LLM 评审（`max_tokens>=8192`）复测，8 类问题显著减少；
对应确定性单测构造错误样本验证拦截/修复。

### P1/P2：LLM 深度评审可选闭环
- 默认仍 `STORY_REVIEW_LLM_ENABLED=false`；
- 真实模型验证后作为可选软评审；`deepseek-flash` reasoning 需 `max_tokens>=8192`；
- 空正文/解析失败只记 warning，不阻断确定性硬门槛；
- 记录 `llm_issues`、`revision_count`、`revision_diff`；
- 可选把 warning 回灌提示/模板做软优化，不覆盖硬事实。

### P2：分层 LLM 生成延迟与默认策略
- 阶段缓存/增量缓存：相同上游与请求签名复用阶段产物；
- 异步预生成：建房/等待阶段后台生成，开局只等未完成阶段；
- 默认策略：仅长故事/用户选择开启分层 LLM，30 分钟短局继续确定性 fallback；
- 验证模型产物主导 v4 字段（对比输出率，必要时强化阶段 prompt/schema）。

### P2/F3：未来长档、实验管理与可选训练
- `story_long` 90–120 分钟单局预算与采样成本；先 1–2 真实新房间观察超长上下文/RAG/伏笔超期/协同；
- 实验管理：报告记录代码版本/模型/档位/样本/基线/指标变化，输出 promote/reject/rollback 建议，CI/定时飞轮；
- 可选训练：先积累真实房间与反馈数据资产，校准 LLM 软评审/人类偏好后再评估奖励排序器与微调。

### 全链路约束（必须继续遵守）
- 复用 `AIDirectorAgent`，不新建调度 Agent；
- 复用 `story_injection`，不新建第二套注入开关，不覆盖用户选择；
- 不做跨局记忆/跨会话战役/多局继承；
- 真实模型 `deepseek-flash` 验收，mock 只做链路/确定性回归，不静默回退 mock；
- 真实模型不可用/额度错误必须如实失败；
- 修改前查 `~/Workspace/RESOURCES.md` 与 `ss -ltn`，只用未登记端口；
- 只读写当前项目根目录；不改同级项目；共享 MySQL/Redis/MinIO 只连接使用，不重启不清理；
- 未经用户确认不 `git push`。

## 八、按需调用记忆 / 文档索引

| 需要了解的内容 | 读取文件 |
| --- | --- |
| 全局架构层与模块归属 | `docs/architecture/PLATFORM_LAYERS.md`、`docs/architecture/layers.json` |
| 当前平台总图谱/交接（本文件） | `docs/memory/2026-12-17_platform_map_and_evolution_handoff.md` |
| 2026-12-17 后续演进计划与交接文档（v6 新入口） | `docs/memory/2026-12-17_followup_evolution_plan_v6_and_handoff.md` |
| 当前演进计划 v5（P0/P1/P2 全量） | `docs/memory/2026-12-16_followup_evolution_plan_v5.md` |
| P0 真实基线验收细节 | `docs/memory/2026-12-17_story_flywheel_p0_baseline_acceptance.md` |
| 故事 Agent 拆分与飞轮拆分演进计划（含 git 基线/回退） | `docs/memory/2026-12-17_story_agent_split_evolution_plan.md` |
| 四档飞轮原始设计 F0–F2 | `docs/memory/2026-12-16_four_tier_story_flywheel_plan.md` |
| 故事深度结构 D0–D5 | `docs/memory/2026-12-16_story_depth_evolution_plan_v4.md` |
| 生成式故事质量评估与 8 条问题背景 | `docs/memory/2026-12-16_generated_story_quality_assessment_and_full_text.md`、`docs/memory/2026-12-16_generative_story_agent_quality_evaluation.md` |
| 黑鸦堡经验与量化规则 | `docs/memory/2026-12-16_sleepless_castle_experience_and_quantification.md` |
| 开局知识边界修复 | `docs/memory/2026-12-15_opening_knowledge_boundary_acceptance.md` |
| 平台演进 v2 / 叙事引导 | `docs/memory/2026-12-15_platform_baseline_evolution_plan_v2.md`、`docs/memory/2026-12-15_narrative_guidance_evolution_plan.md` |
| 评测与验收纪律 | `CLAUDE.md`、记忆 `read-gm-responses-before-advancing` |

后续对话建议流程：
1. 先读本文件第二节～第七节，判断任务所属层与计划阶段；
2. 涉及具体模块时再用 `scripts/layers.py find <关键词>` 或读源码；
3. 做验收前读对应验收记录与记忆纪律，按真实模型逐回合检查 GM 叙事；
4. 计划/基线更新后同步更新本文件与记忆索引。
