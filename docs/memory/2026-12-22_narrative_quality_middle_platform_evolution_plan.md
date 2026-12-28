# 叙事质量中台演进计划（2026-12-22）

> 目标：把“单篇故事的问题”沉淀为“可复用的叙事质量经验”，形成
> **完整故事 `.md` → 隔离评测实例 → 结构化修改建议 → 平台改写 → 复评 → 脱敏经验入库 → 更新规则/基准** 的闭环。
> 原则：不针对具体故事打补丁；黄金集只提炼叙事节奏与结构指标，不复制具体意象、人名、地点、机构、事故和固定短语。

## 一、平台边界

### 评测子中台（Evaluation Subplatform）
- 输入：跑完一个完整故事的 `.md`（平台导出的标准章节格式；兼容自由 Markdown 章节解析）+ 故事元数据。
- 隔离：每个 `.md` 创建一个独立、无跨故事历史的评测上下文/实例；模型版本锁定并记录；**不是为每个 `.md` 新建基础大模型**。
- 标准：飞轮既有叙事质量要求 + 本次沉淀的叙事质量量表 `narrative_quality.v1`：
  1. **内容保真**：核心机制/标题/标签/开场/GM 真相/结局必须一致；真相具体化（动机、机制、去向/身份、证据）。
  2. **线索去同构**：每条线索有独立来源、独立信息、独立验证方式；至少两条可交叉印证或互相矛盾；误导线索有反证路径；关键线索不能因跳线永久消失。
  3. **NPC 具体化**：核心 NPC 有姓名、身份、动机、隐瞒内容、信任条件、口吻；世界行动者有“知道/隐瞒/可提供线索”档案。
  4. **SAN 与结局**：SAN 触发绑定核心机制；失败产生短期疯狂/恐惧症/强迫行为等叙事后果，不只扣点；结局对应真相、救人、自保、牺牲、失败等价值选择，不复用通用模板。
  5. **对局与节奏**：避免开场行动重复；核心异常至少出现两次可验证现象；同伴行动转化为独立线索/信任变化；安全时长下单局 6–8 回合。
  6. **文风与结构原创**：黄金集只校准转折、线索数量、揭示节奏和叙事结构，禁止具体意象/短语复用；检测模板化重复表达。
  7. **叙事基础**：连贯性、因果、角色动机、氛围、玩家能动性。
- 输出：
  - 结构化评分、硬门槛问题、证据引用；
  - **面向当前故事的修改简报**（可在本次改写中引用具体情节/意象）；
  - **脱敏经验卡**（去掉专名和具体情节，只保留结构问题、原则、可复用约束与检查提示）。

### 数据子中台（Data Subplatform）
- 版本化保存：原始 `.md` 制品、章节解析、元数据、评测报告、修改简报、复评血缘、脱敏经验卡、后续人工标注和基准集。
- 去重与生命周期：经验卡按维度/模式/约束指纹聚合，状态从 `candidate` 逐步演进为 `validated`/`active`/`retired`。
- 扩展性：评测与数据分离；后续可挂接试玩分析、长线战役一致性、角色 Agent 质量、成本/延迟等子中台；所有表与报告带 `schema_version`、`rubric_version`、`prompt_version`、`model`。

## 二、分阶段推进

### Phase 1（本轮开始）：最小闭环垂直切片
- 新增层归属 L8 的中台模块：
  - 领域量表/解析/确定性检查/脱敏：`app/domain/narrative_quality_platform.py`
  - 评测子中台：`app/application/narrative_eval_platform.py`
  - 数据子中台：`app/application/narrative_data_platform.py`
  - 平台门面与子中台注册：`app/application/narrative_platform.py`
- 新增数据表：`narrative_artifact`、`narrative_evaluation`、`narrative_experience`。
- 新增 API 前缀 `/api/v1/quality-platform`：
  - `GET /subplatforms`
  - `POST /evaluations`
  - `GET /evaluations/{id}`
  - `POST /evaluations/{id}/revisions`
  - `GET /artifacts/{id}`
  - `GET /experiences`
- 验收：
  - 单元测试覆盖解析、确定性硬检查、LLM 隔离上下文、脱敏防泄漏、复评血缘、API；
  - 真实模型 `deepseek-flash` 对当前房间完整 `.md` 完成一次真实评测，产出结构化修改建议与脱敏经验，并记录模型、rubric、证据；
  - 不改当前故事、不把具体故事意象写入跨故事经验库。

### Phase 2：接回生成/改写平台
- 平台侧读取 `revision_brief`：按章节/线索/NPC/SAN/结局拆分改写任务，改写后自动创建修订制品并复评。
- 将 `narrative_quality.v1` 硬门槛接入故事生成后的 gate；软评分接入飞轮基线，记录 promote/reject/rollback。
- 在生成/评审提示词中加入“黄金集只作结构参照”的否定约束，并增加具体短语/意象复用检测。

### Phase 3：体验与扩展
- 评测任务队列、批量 `.md` 导入、报告 diff/趋势视图、人工抽检与校准页。
- 子中台插件化注册（评测/数据之外的扩展）；统一 schema 版本、权限、审计和成本统计。

### Phase 4：飞轮数据治理
- 经验卡候选 → 校验 → 生效/退役；只有经过复评证明有效的经验才进入生成约束或提示词。
- 跨故事回归集与留出集，防止评测器自嗨或对单篇过拟合。

## 三、当前不变式

- 不改写历史房间故事文件来“验收通过”；评测只读输入 `.md`。
- mock 只用于测试链路；真实模型验收失败必须显式标注，不静默回退。
- 具体故事专名/情节只用于本次 `revision_brief`；进入数据子中台的经验卡必须脱敏。


## 四、推进状态（2026-12-22 更新）

- Phase 1 已完成：评测子中台、数据子中台、API、真实模型评测验收。
- Phase 2 已完成：自动改写→复评闭环、飞轮叙事质量指标、故事生成确定性叙事质量 gate、数据总览、批量 CLI。
- Phase 3 已完成：评测 diff、趋势数据 API、经验卡生命周期治理（状态机 + review history）、持久化任务队列与后台 worker、子中台扩展注册。
- Phase 3 控制台 UI 已完成（`/quality-platform`）：提交任务、评测详情、Diff/趋势、经验卡治理。
- Phase 3 后续：更细的成本/权限审计与人工校准导出。
- Phase 4：经验卡从复评验证进入生成约束/提示词的自动回流与回归评估。


## 五、Phase 4 推进状态（2026-12-22）

- 已实现 active 脱敏经验卡读取与经验集合 fingerprint；
- 已注入故事 draft LLM、分层生成阶段 LLM 与故事审查 LLM 提示词；
- 已实现回归对比 API：`POST /api/v1/quality-platform/regressions` → promote / reject / rollback；
- 控制台展示当前 active 经验上下文状态；
- 已实现回归驱动经验生命周期 `experiences/rollout`（promote/rollback/reject + dry-run）；
- 已实现跨故事人工校准导出 `calibration/export`（含原文/问题/人工评分占位字段）；
- 后续：人工校准结果回写与校准集版本管理（2026-12-24 决定跳过人工评测阶段）、自动生成约束复测的长跑回归。
- 2026-12-24 已落地自动回归长跑：跨故事回归集（regression/holdout）+ 周期调度 worker + 基线配对评测 + 留出门禁 + 可选经验卡自动流转；详见 `docs/memory/2026-12-24_narrative_regression_longrun.md`。
- 2026-12-24 真实模型验收完成（`deepseek-flash`，跨故事回归集 v1/v3）：首轮因结论字段别名导致空结论、NPC 同义字段重复，门禁 `rollback`；修复结论字段回填与 NPC 分列渲染后，v3 基线 run 4 平均 82.0（通过率 50%，硬门槛失败 1），active 经验候选 run 5 平均 89.0（+7.0，通过率 100%，硬门槛失败 0，各维度未回退），最终决策 `promote`；全量测试 1056 passed。


## 六、下一阶段推进计划（2026-12-24 评审后）

> 评审结论：现有评测与飞轮框架链路完整、门禁有效，但存在「单样本噪声大、偏静态文档合规而非对局体验、经验卡整包生效缺归因」三类短板。
> 本轮只推进以下三项；**人工校准集/finding 词表闭集暂缓（2026-12-24 决定先不做）**。

### 6.1 评测信号扩样与降噪（优先）

- **多种子/多用例采样**：回归运行支持 `samples_per_case`（默认至少 3 次独立生成）或把回归集扩到 6–8 条用例（regression/holdout 各至少 3 条），每次运行保留逐样本结果与聚合结果。
- **统计化决策**：配对对比展示均值、方差/置信区间；`decide_narrative_regression` / `finalize_suite_regression_decision` 的维度回退判断由单样本 -0.5 改为多样本下达到统计显著才触发；结果记录样本数与波动指标。
- **评审噪声控制**：LLM 评审使用低温度或多次采样取稳健分（记录每次分数与模型）；同一运行内生成与评审模型的随机性需在报告中可观测。
- **验收**：同一经验集连续重复运行多次，决策不再因单次抽样在 promote/rollback 间翻转；新增单测覆盖多次采样聚合、置信区间与显著回退门槛；一次真实模型多采样回归验收记录模型、样本数、均值/区间与决策。
- **涉及**：`app/application/narrative_regression_service.py`、`app/application/narrative_eval_platform.py`、`app/application/narrative_experience_service.py`、`app/domain/narrative_quality_platform.py`、迁移与 CLI。

### 6.2 经验卡单卡归因、精简与跨故事多样性治理

- **单卡归因实验**：对 active 经验集做 leave-one-out / 分组对照（整包 vs 去掉某条卡），在回归集上配对复评，输出每条卡的效果估计（分数、维度、通过率、硬门槛变化）并落库/落报告；低效、重叠或负向卡转入 `retired`，保留精简 active 集（设数量上限与同维度去重提示）。
- **跨故事多样性指标**：对同一回归周期生成的故事统计词汇/句式/意象相似度与结构分布（n-gram 重复、起句/收尾骨架、章节模板、结局分布），写入回归报告；多样性明显塌缩时在决策原因中提示或阻断 promote，避免经验约束把故事压成同一模板。
- **留出集轮换**：holdout 用例定期轮换并版本化，当前 holdout 长期封存、不做日常决策依据；调度 worker 支持标记/切换留出集。
- **验收**：产出至少一份真实模型的单卡归因报告并据此完成一次 active 集精简；回归报告包含多样性指标且有单测；holdout 轮换流程有测试与文档。

### 6.3 对局体验数据纳入飞轮

- **端到端试玩采集**：生成故事后创建真实房间，按脚本化/自动玩家推进完整对局（真实模型、禁止 mock 回退），逐回合采集：线索发现与验证、失败检定代价、NPC 信息边界是否泄露、重复句式/跳关、节奏回合数、结局分布与（如有）玩家评分。
- **接入评测与回归**：将试玩结果以独立 `playtest_report`（带 `schema_version`、模型、回合数、剧本/自动玩家版本）关联到制品与评测；飞轮与回归报告同时展示静态文档分与对局指标，并为关键对局红线（如跳关、提前泄露真相、失败无后果）提供可选门禁。
- **验收**：用真实模型与真实房间跑通至少一部完整故事的逐回合试玩采集，报告在 `/quality-platform` 可查；回归运行可展示对局指标；新增测试覆盖采集、血缘关联与门禁逻辑。
- **涉及**：`app/application/game_service.py`、对局编排/自动玩家脚本、`app/application/flywheel_service.py`、`app/application/narrative_*`、评测与回归报告 schema。

### 推进顺序与非目标

- **顺序**：6.1（先让决策信号可信）→ 6.2（治理经验集与多样性）→ 6.3（接入对局体验，工作量最大）。
- **非目标（本轮不做）**：人工校准集构建与人工评分回写、LLM finding 词表闭集与人工一致性校准；继续保留 `calibration/export` 能力，但不作为本轮验收项。

### 本轮推进状态（2026-12-24 完成）

- **6.1 已完成**：多种本聚合（默认 3 样本/用例、回归关闭阶段缓存）、统计显著性决策与 `ignored_dimension_drops`、跨故事多样性指标与门禁、调度默认排除留出集；真实模型 v4 验收 run 7（基线，3 样本）与 run 8（active，3 样本）：平均分 84.67→87.0（+2.33）、通过率 16.7%→33.3%、硬门槛失败样本 -1、多样性 0.0183→0.0132 未塌缩，最终 `promote`。
- **6.2 已完成**：单卡 leave-one-out 归因（含 `target_experience_ids`、归因表、prune）、留出集轮换与封存、同维度/低效卡退役能力；全量测试与 MySQL 迁移测试通过；真实模型归因抽检 id 8（+4.0）与 id 68（+4.5）均为正向卡，未触发退役，细节见 `docs/memory/2026-12-24_narrative_governance_playtest.md`。
- **6.3 已完成**：`NarrativePlaytestService` 真实房间逐回合试玩采集 + 红线门禁 + `narrative_playtest_report` 落库 + API/汇总/飞轮接入 + 回归 `playtest_turns` 血缘关联；真实模型试玩验收通过（room 183，2 回合，2 检定/1 失败有后果，红线全过）。
- **测试与治理**：`python -m pytest -q` 全量通过；`scripts/layers.py check` PASS（11 层 / 171 模块）。
- **未做（按约定暂缓）**：人工校准集与 finding 词表闭集。


## 七、房间 Agent 规划与工具调用评测/修改（2026-12-24 新增）

> 问题：对局主持 Agent（房间 Agent）的**规划能力**与**工具调用能力**，能否被当前评测中台评测并修改？

### 7.1 现状判断

**可观测、可部分统计，但还不能作为一等评测维度并自动修改。**

1. **已有观测数据（可复用底座）**
   - `TurnSnapshot`（回合快照）已记录：`intent_label/intent_source/intent_pre`、`routing_decision`、`planned_tools`/`plan_tool_calls`、实际 `tool_calls`（含 `ok`）、`plan_retry`、`guide_attempt_count`、`replan`、RAG 命中、叙事校验/语义审查、账本审计、账本快照等；
   - `diagnosis_service.diagnose_snapshots` 聚合了意图、预分类、工具失败、规划重试、引导卡住、重规划、路由来源、幻觉/校验问题；
   - `flywheel_service.summarize_room` 产出 `tool_failures`、`plan_retries`、`intents`、`routing_sources`、`guide_stuck`、`replans` 等；
   - `story_eval_service.room_report` / `story_gate_service` 提供房间结构门禁（如 `no_visible_tool_errors`、每回合单检定、单 AI 消息等）；
   - `narrative quality middle platform` 当前负责的是**故事文档 Markdown**的评测、修改简报、自动改写、脱敏经验与回归；`story_planning_report` 评的是**故事蓝图规划**，不是运行期房间 Agent 的逐回合规划。
2. **当前缺口**
   - 没有面向房间 Agent 的专门 rubric/维度：规划正确性（是否需要工具、选对工具、参数正确、顺序/依赖、是否该重规划）与工具调用质量（选型准确率、参数错误、多余调用、失败恢复、副作用正确、权限/知识边界、成本/延迟）没有评分与修订简报；
   - 现有指标偏**计数/事后聚合**（`tool_failures`、`plan_retry`），缺少带预期答案的案例集（该回合必须调用/禁止调用哪些工具、期望状态变化）与逐回合结构化追溯；
   - **没有自动修改闭环**：叙事质量的 `revision_brief → 自动改写 → 复评 → 脱敏经验 → 回归 promote/rollback` 只作用于故事生成/改写/审查提示词；`active` 经验卡注入的是故事生成阶段，不会自动修改房间 Agent 的规划提示词、工具描述、工具选择/重试策略；
   - 飞轮 `agent_host` 基线已有指标与反馈归因，但晋升的是实验结论/人工改动，没有“评测→结构化修改→版本化配置→复评→晋升/回滚”的自动回流。

### 7.2 推进方案

#### 7.2.1 评测：把规划与工具调用做成一等维度

- **定义版本化 rubric**（放入领域数据表，不绑定具体房间/故事）：
  - 规划能力维度：意图理解、工具必要性判断（该用/不该用）、工具选型准确率、参数与前置校验、调用顺序/依赖、失败后恢复/重规划、知识边界与权限安全、目标—状态一致性；
  - 工具调用维度：调用成功率、参数 schema 合法率、无效/重复调用率、失败恢复率、副作用正确性（状态/事件是否与预期一致）、危险/越权调用拦截、平均调用数与 token/延迟成本。
- **结构化轨迹（先补数据契约）**：
  - 把 `TurnSnapshot` 中的 `planned_tools`、`plan_tool_calls`、实际 `tool_calls`、`tool_result`、重试/重规划、耗时与状态差分归一为带 `schema_version` 的 `HostAgentTrace`（只读投影，不改变对局逻辑）；
  - 每个调用记录：意图、计划调用列表、实际调用列表、每个调用的参数、ok/error、耗时、状态副作用摘要、是否重试、是否越权/被拦截。
- **确定性 + LLM 双层评审**：
  - 确定性：required_tools/forbidden_tools 命中、参数 schema 校验、重复/无副作用调用、失败无恢复、权限/知识边界泄露、`plan_retry` 循环；
  - LLM（隔离上下文，仅读公开状态与轨迹，不读 dm/暗骰）：判断规划是否合理、是否存在更优工具路径、是否与玩家意图/当前节点一致；
  - 产出 `planning_revision_brief` 与 `tool_calling_revision_brief`，风格对齐故事中台的 `revision_brief`。
- **案例集与门禁**：
  - 建立数据驱动的房间 Agent 评测用例（普通行动/需要检定/需要线索发现/节点推进/失败检定/重规划/越权工具请求/无需工具的直接叙事等），每例声明期望工具集合与预期状态变化；
  - 接入 `other_eval_platform`（新增评估器 `host_agent_planning` / `host_agent_tool_calling`）、`room_report` 与 `flywheel`，并支持与基线配对比较（promote/reject/rollback）。

#### 7.2.2 修改：建立版本化配置的“评测→修改→复评”闭环

- **明确可自动修改的白名单面**（不改规则引擎代码、不改工具实现安全边界）：
  - 房间 Agent 规划/主持提示词模板（版本化 prompt）；
  - 工具选择/描述/分组与使用示例（tool catalog 提示层）；
  - 规划输出 schema 约束、重试/重规划/回退策略参数、模型/温度等配置。
- **闭环实现**：
  - 以评测 `revision_brief` 驱动受控改写这些版本化配置（参考 `narrative_rewrite_platform` 的模式，但只输出/应用配置差异，不直接改源码）；
  - 使用相同回合快照/回放与真实房间重跑评测，做配对比较；
  - 沿用飞轮 promote/reject/rollback 与 lineage（配置版本、模型、Prompt 版本、指纹、审计历史）；默认需要人工确认后再推进为 active 配置；
  - 与故事经验库隔离：规划/工具经验卡进入单独的经验命名空间，避免污染故事生成提示词。

#### 7.2.3 阶段与验收

- **Phase A（可评测）**：完成 `HostAgentTrace` 投影、规划/工具 rubric、确定性检查、LLM 评审、案例集与 `other_eval_platform`/`room_report`/飞轮接入；验收：一局真实房间能输出逐回合规划/工具评分与修改简报，回放/离线样例可复现。
- **Phase B（可修改）**：把 `revision_brief` 转为版本化规划/工具配置改写，支持配对复评与 promote/rollback 审计；验收：至少一条配置改写实验完成“基线→改写→复评→决策”全链路，真实模型下指标提升且无安全/知识边界回退。
- **Phase C（扩展）**：引入更复杂的工具链（多步依赖、多 Agent 协作 A2A、战斗/物品/仓库工具）与成本/延迟约束，支持按规则集/玩法模式分别建立基线。
- **非目标**：不让房间 Agent 自动修改代码、规则引擎或工具实现；不自动开放危险工具权限；不把 mock 结果作为验收；故事 Markdown 评测与房间 Agent 评测保持独立子中台，通过统一血缘与飞轮汇总关联。


## 八、修改方案：提升自动生成故事通过率（2026-12-24 新增）

> 目标：在保持现有 rubric 与门禁不变的前提下，把 v4 多采样通过率从 **33.3%（2/6）提升到 ≥66%（4/6）**，优先消除高频失败项 **SAN 机制缺失** 与 **NPC 占位/矛盾**，同时维持平均分（≥87）与多样性不退化。

### 8.1 根因定位（v4 失败样本）

| 失败项 | 直接原因 | 根因 |
| --- | --- | --- |
| `san.mechanic_absent`、`san.missing_mechanic`、`san_endings.missing_san_mechanism` | 评测 Markdown 看不到 SAN 机制，或 SAN 触发未绑定核心异常/结局 | `render_story_sheet_markdown` 未渲染 `san_triggers` 章节；outline 阶段白名单/提示词不含 `san_triggers`，模型无法产出/改写，只能沿用确定性 fallback 的通用触发；SAN 触发结构缺失败症状/恢复条件/关联机制字段 |
| `npc.placeholder_and_overknowledge` | NPC 档案占位/模板化、知道不该知道的事 | fallback 与部分模型输出使用通用“知情者/见证人”文案，缺具体身份与知情边界 |
| `npc.witness_internal_contradiction`、`npc.template_placeholder_contradiction` | 证词与线索/真相/其他证词矛盾 | NPC 字段别名多（`motivation/goal/desire`、`secret/hidden_identity`），缺统一裁决；证词未与 `clue.source_npc`/`gm_truth`/证据链做确定性对齐 |

### 8.2 P0-1 SAN 机制补全与可见化（最高优先）

涉及：`app/application/story_stage_llm_service.py`、`app/application/story_generator_service.py`、`app/domain/story_graph.py`、`app/domain/narrative_quality_platform.py`。

- **评测渲染补章节**：`render_story_sheet_markdown` 增加 `## 理智触发（SAN）`，每条渲染所属节点、触发场景（绑定核心异常/机制）、检定类型、成功/失败损失、失败具体后果（短期疯狂/恐惧症/强迫行为/感官失真）、恢复或持续影响、关联线索/结论/结局；同时渲染机制说明（异常机制如何导致理智检定）。
- **让模型能产出 SAN 触发**：`STAGE_ALLOWED_FIELDS["outline"]` 加入 `san_triggers`；按评估结果决定是否加入 `STAGE_REQUIRED_RETURN_FIELDS["outline"]`；outline 提示词要求每种核心异常至少 1 次 SAN 触发且绑定核心机制/节点/结局，并给出失败代价与恢复/持续影响字段；`STAGE_INSTRUCTIONS["outline"]` 同步补充。
- **确定性归一与兜底**：新增 `normalize_generated_san_triggers`，校验 `node_id` 存在、补全默认检定类型/损失、`trigger` 必须引用核心机制或 `case_facts`、去重并保证至少一条绑定核心异常；fallback 触发从 `case_facts` 与机制标签派生，带失败症状/恢复条件，去掉逐节点同一模板；模型漏返回时确定性补全并记录 repair 血缘。

### 8.3 P0-2 NPC 结构统一与一致性校验

涉及：`app/application/story_stage_llm_service.py`、`app/application/story_generator_service.py`、`app/domain/story_depth.py`（或 NPC 归一模块）、`app/domain/narrative_quality_platform.py`。

- **统一 NPC 规范字段**：characters 阶段后确定性归一，合并 `motivation/goal/desire`、`secret/hidden_identity`、`identity/public_identity/role` 等别名；每名核心 NPC（含 antagonist）补齐姓名/稳定称谓、身份、动机、隐瞒、口吻、信任条件、知道什么/在何条件下提供线索。
- **剔除占位与越界知情**：检测“知情者/见证人/未命名/待定/无”等占位档案并补全或重新生成；每个 NPC 的 `knowledge` 必须映射到现有线索 ID 或 `gm_truth` 事实，越界则按 `knowledge_tiers` 裁剪。
- **证词一致性裁决**：确定性对照 NPC 证词/秘密与 `gm_truth`/`case_facts`/关联 `clue.text`；冲突时以 `gm_truth + 已存在线索` 为准修正；若设计为误导，则改为 `misleading` 线索并绑定反证线索。

### 8.4 P0-3 生成后修复通道（不改门禁）

- 在 `generate_layered_story` 投影之后、返回之前增加 `repair_story_quality_contract(story)`：只做结构补全与一致性归一，不新增未经事实支持的情节；修复项写入 `story["quality_repairs"]`（字段、原因、来源）供审计与回归定位。
- 不修改评分器、不降低 error 判定标准；修复后仍有缺陷则如实失败。

### 8.5 P1 经验与评测配合

- 现有 active 经验卡中的 SAN/NPC 约束只靠提示词；本轮把关键约束下沉到确定性契约（8.2–8.4）。
- 修复后复测若仍有 SAN/NPC 失败，再补充/替换脱敏经验卡（不绑定具体故事/专名）。
- 不新增固定字段名/固定句式硬编码；校验围绕 rubric 语义结构（触发、机制、代价、知情边界）。

### 8.6 P2 验证与验收

- **单元测试**：SAN 章节渲染、`san_triggers` 白名单/归一/修复/去重、NPC 字段别名合并、占位检测、越界知识裁剪、矛盾裁决；构造 v4 失败同型 fixture 验证对应 error code 不再出现。
- **真实模型回归验收**：使用 suite 4（2 用例 × 3 样本）重跑 baseline 与 active，对比 v4 run 7/8：
  - active 通过率 ≥ 4/6（66.7%），`san.*` 与 `npc.*` error 显著下降/归零；
  - 平均分不低于 87，多样性门禁不触发，过拟合门禁正常；
  - 逐样本人工阅读 SAN 与 NPC 段落，确认不是“为过检查而写字段”。
- **后续扩样**：通过率达标后，将回归集扩到 4–6 条用例（regression/holdout 各至少 2–3 条），避免对 2 条用例过拟合。
- **不做**：不放宽 `passed` 判定；不恢复已暂缓的人工校准集与 finding 词表闭集；不把 mock 结果作为验收。

### 8.7 执行顺序

1. 先做渲染 + SAN 白名单/归一（改动集中、直接命中高频失败）；
2. 再做 NPC 归一与一致性修复；
3. 先小规模真实验证（1–2 条用例单样本）确认无回归，再跑完整 v4 多样本验收；
4. 若通过率仍不足，再考虑针对性经验卡或扩 regression 用例，而不是动门禁。

### 8.8 实施状态（2026-12-24）

- **已实现**：
  - SAN 评测可见化：`render_story_sheet_markdown` 新增「理智触发（SAN）」章节，渲染节点、检定、损失、触发、机制绑定、失败后果、恢复/持续影响与关联线索/结论/结局；
  - 世界阶段白名单与提示词允许并引导模型产出 `san_triggers`；确定性生成、分层生成与最终修复均归一 SAN 触发（补全机制/失败后果/恢复条件、过滤悬空引用、按关联线索节点对齐 `node_id`）；
  - NPC 规范字段与一致性：统一 `goal/motivation/desire`、`secret/hidden_identity`、`voice`、`trust_condition`、`knowledge/knowledge_tiers`；裁剪越界知识/泄密台词、对齐线索 `source_npc`、补充来源线索知识；反派默认 `desire/fear/flaw/mask` 与普通 NPC 区分；
  - 生成后修复通道 `repair_story_quality_contract`（记录 `quality_repairs` 血缘，不新增事实、不改门禁）；蓝图同步扩展为各阶段字段 + `extra_fields` 同步；
  - `case_facts` 字段别名归一（`who/when/where/why/how/key_item` → 规范字段）；案件事实为兜底占位值时，NPC 文案与知识不再引用“失踪者/中的主要现场”，避免设定模板污染；
  - 提示词补充：规则例外需写明条件/代价、开场不重复首节点、时间线一致、SAN 现象与机制一致、关键道具持有位置唯一一致。
- **真实验收进展**：
  - 小规模验证（active，1 样本/用例，run 11）：`reg` 91 分通过、SAN/NPC 硬门槛归零；`holdout` 仅 `core_rule_chronology_conflict`；
  - v5 基线 run 12（3 样本/用例）：通过 2/6（33.3%），平均 85.83，**`san.*` 硬门槛为 0**；剩余错误转为 NPC 身份/占位/反派冲突、面具矛盾、开场重复首节点、机制时间不一致；
  - v5 active 首轮 run 13（3 样本/用例）：通过 **3/6（50%）**，平均 90.17（+4.34），通过率 +16.7pp，硬门槛 -1，最终 `promote`；`npc.*` 硬门槛为 0，仅剩 `san_node_mismatch`、`dangling_clue_reference` 及少量规则例外/节奏/时间线问题；
  - 针对 run 13 暴露的 SAN 引用/节点错配与规则例外/开场重复/时间线问题已补归一与提示词；run 14 因真实模型网络 `Temporary failure in name resolution` 失败（部分样本：reg 2/3 通过、holdout 首样本通过）；随后修复占位事实污染与 `case_facts` 别名；
  - run 15 复跑因模型输出非法 JSON（characters 阶段重试 2 次失败：`Expecting ',' delimiter`）中止；已完成样本 reg 0/2 通过（失败为 `mechanism_vs_scene_contradiction`、`timeline_window_inconsistency`、`content.mechanism_direction_and_timing_conflict`、`npc.template_placeholder_and_duplicate_attribute`）。已将默认阶段重试次数从 2 提升到 3 以降低偶发 JSON 语法失败。
- **测试与治理**：全量测试 **1072 passed, 5 warnings**；`scripts/layers.py check` PASS。
- **目标达成情况**：本轮通过率最好结果为 **3/6（50%）**（run 13，平均 90.17、最终 promote），基线 2/6（33.3%），**尚未稳定达到 4/6（66.7%）目标**。当前失败已从系统性 SAN/NPC 契约缺失转为模型语义一致性（机制与场景/时间线/道具保管/规则例外）与偶发输出语法错误；后续需要更强的生成期一致性评审/修订闭环（或多次采样选优）才能稳定越过 66%，不应通过放宽门禁达成。


## 九、自动生成故事一致性修复与鲁棒性演进计划（2026-12-24 新增）

> 背景：第八节已消除系统性 SAN/NPC 契约缺失，但真实模型通过率在 33%–50% 波动；当前瓶颈是**语义一致性**（机制/场景/时间线/道具保管/规则例外）与**模型输出语法鲁棒性**。目标：在不放宽门禁的前提下，将多种本通过率稳定提升到 ≥66%（4/6），平均分 ≥87，多样性不退化。

### 9.1 阶段输出鲁棒性（P0）

- **JSON 容错解析**：`StoryStageLLM._call_http` 解析增加容错（`strict=False` 允许字符串内换行、去除尾逗号/代码围栏/前后解释文本、常见全角引号纠正尝试），只在修可解析为对象时接受；无法修复时显式失败并保留原始错误摘要。
- **重试与反馈**：阶段默认重试次数 3（已调整）；在重试时向模型附带上一轮解析/校验错误摘要（截断），要求只返回完整 JSON；仍失败时由流水线按阶段显式报错，不静默回退 mock。
- **验收**：单测覆盖尾逗号、字符串换行、围栏/前后缀、非法输入拒绝；真实模型抽样中因语法错误导致整次运行失败的比例下降。

### 9.2 确定性一致性 Lint 与修复（P0）

- 新增/扩展生成后修复通道（`repair_story_quality_contract`）与领域检查：
  - **开场—首节点重复**：比较开场文本与首节点 `required_facts`，语义/字面高重叠的事实从首节点移除并改写为验证动作或新信息，记录 `pacing.opening_duplicate_required_fact`；
  - **NPC 重复属性与角色冲突**：检测多个 NPC 的 `desire/fear/flaw/mask/goal` 完全相同或高度相似，按角色身份差异化改写；反派的 role 与普通 NPC 冲突时补充幕后标识；占位姓名/空壳档案检测与补全；
  - **道具保管一致性**：对关键道具 `key_item_provenance`、节点 `key_items`、线索/真相中的持有位置做结构化冲突检测与归并；
  - **时间线锚点**：对 `timeline_anchors`、gm_truth、线索中日期/时段做同事件冲突检测，优先以结构化锚点统一，无法自动判定的记录为待修订。
- 修复只做结构/文案一致性归一，不新增未经事实支持的情节；所有修复写入 `quality_repairs` 血缘。
- **验收**：每类修复有对应单测与 fixture；修复后确定性检查不新增 error。

### 9.3 LLM 一致性修订闭环（P1）

- 新增 `StoryConsistencyService`（生成后、评测前）：
  - 输入为确定性一致性报告 + 精简故事字段（gm_truth、world_facts、timeline_anchors、key_nodes required_facts、clues 关键字段、key_items provenance、endings、npcs 关键字段、san_triggers）；
  - 输出受限 patch schema（只允许修订叙事文本/一致性字段，不允许改节点拓扑、线索 ID、结局 ID 等核心结构）；
  - 校验：结构校验 + 核心快照不变 + 确定性 lint 复跑不得新增问题；
  - 记录 `story["consistency_revision"]`（模型、问题列表、修改字段、是否接受）；默认关闭，可通过配置/回归运行显式开启；
  - 真实模型不可用时显式失败或跳过并记录，不静默回退。
- **验收**：注入 fake LLM 的单测覆盖接受/拒绝非法 patch/核心保护/记录血缘；真实模型小规模对照（开/关修订）在同一用例上减少机制/时间线矛盾。

### 9.4 生成与回归观测（P1）

- 在故事 `story_review`/`quality_repairs`/`consistency_revision` 与回归结果中记录一致性修复统计（各失败类别计数）；
- 回归样本保留阶段解析失败分类（语法/超时/网络/截断），便于区分模型能力问题与系统鲁棒性问题；
- 可选：对同一用例生成多个候选时按确定性一致性得分选优（产品侧 best-of-N），但回归通过率仍按逐样本统计，不在评测中作弊。

### 9.5 验收与非目标

- **验收**：全量单测通过；真实模型 v6 回归集（2 用例 × 3 样本，baseline 与 active）active 通过率 **≥4/6（66.7%）**；`san.*`/`npc.*` 语义冲突显著下降；平均分 ≥87；多样性门禁不触发；语法错误导致整次运行失败率明显下降。
- **非目标**：不放宽 rubric/硬门槛；不把 mock/缓存结果当验收；不让自动修订改规则引擎或核心事实拓扑；不引入未经评审的大模型自改代码闭环。

### 9.6 执行顺序

1. 9.1 JSON 容错解析与重试（先消除非质量性整次失败）；
2. 9.2 确定性 Lint/修复（开场重复、NPC 重复属性/反派冲突、道具/时间线可判定项）；
3. 9.3 LLM 一致性修订闭环（配置/回归可开启，带结构与核心保护校验）；
4. 9.4 观测统计接入 + 单测；
5. 9.5 真实模型 v6 多种本验收，未达 66% 继续按失败类别收敛。

### 9.7 实施状态（2026-12-24，已开始推进）

- **9.1 已实现**：
  - `parse_stage_json`：容错解析阶段输出（BOM/代码围栏/前后解释文本/尾逗号/字符串内换行/全角引号转义），非法 JSON 仍显式报错；
  - 系统提示强调合法转义与英文逗号；阶段默认重试次数已提升到 3。
- **9.2 已实现（第一批）**：
  - 生成后修复通道新增：开场—首节点 `required_facts` 重复裁剪并改写为新的验证动作；
  - NPC 属性去重：`desire/goal/fear/flaw/mask` 重复时按模板与角色身份差异化改写；反派 role 与普通 NPC 冲突时补充「幕后主使」标识；
  - 既有 SAN 引用过滤/节点对齐、NPC 来源对齐/越界知识裁剪继续生效；所有修复写入 `quality_repairs`。
  - 道具保管一致性：新增 `repair_item_custody_conflicts`，对同一关键道具跨节点的持有者/获取路径冲突按初始 `setup_node` 归并（存在明确转移标记时保留），并清理 provenance 中悬空 clue 引用；
  - 时间线锚点：复用既有 `build_timeline_anchors` / `timeline_validation_issues` 的确定性重建与校验（多时段缺锚/日期倒退/时刻矛盾会自动重建），本次补充修复测试与记录。
- **9.3 已实现**：
  - 新增 `StoryConsistencyService`（`app/application/story_consistency_service.py`，已注册 L8）：受限 patch schema（只允许 `gm_truth/world_facts/timeline_anchors/san_triggers/key_nodes/clues/endings/npcs`），核心签名校验（case_facts、节点 links、线索/结局/NPC 关键属性不可变），应用后复跑 SAN 归一与确定性修复并二次校验；记录 `consistency_revision`（applied/rejected/no_patch/failed/unavailable）；
  - 配置：`story_consistency_llm_enabled` 默认关闭，`narrative_regression_consistency_review` 默认关闭；回归生成可显式开启；真实模型未配置时记录 unavailable，不静默 mock；
  - `generate_layered_story(..., consistency_review=..., consistency_llm_call=...)` 已接入修订闭合并同步蓝图。
- **9.4 已实现**：
  - 回归样本记录 `quality_repairs_count`/`quality_repair_actions`、`consistency_revision_status`/`changed_keys`，并写入制品 metadata；
  - 用例摘要记录修复数与修订状态集合；运行结果新增 `consistency` 汇总（修订状态分布、修复总数与动作计数）；
  - 失败分类 `classify_regression_failure`：`json_syntax` / `network_or_api` / `truncated` / `other`，写入样本 `failure_kind` 与运行 `error_kind`；
  - 相关单元测试已补。
- **测试与治理**：新增 JSON 容错解析、NPC 属性去重/反派冲突、开场重复裁剪、道具保管冲突归并、一致性 patch 接受/拒绝/不可用、分层生成接线、失败分类与一致性汇总测试；全量测试 **1078 passed, 5 warnings**；`scripts/layers.py check` PASS（11 层 / 172 模块）。
- **真实小规模验证（run 16，active 1 样本/用例，开启 `NARRATIVE_REGRESSION_CONSISTENCY_REVIEW=true`）**：
  - `reg_tide_lantern`：**94 分通过**，无硬门槛失败（本轮最高分）；`holdout_clockmaker_floor`：89 分，仅 `clue.missing_holder_and_source`（不属于 SAN/NPC/时间线/机制矛盾）；
  - 整体对比基线 run 12：平均分 +5.67、通过率 +33.3pp、硬门槛失败 -3；因单样本 holdout 低于 3 样本基线触发留出集回滚保护（单样本噪声），不改变机制结论。
  - 说明：run 16 启动早于 9.4 观测字段上线，故其结果未记录 `consistency_revision`/`quality_repairs` 统计；后续 v6 运行使用最新代码。
- **9.5 当前状态（2026-12-28）**：
  - v6 基线 run 18（一致性修订截断/拒绝）平均 84.67、通过 1/6；修复"最小 patch + 截断重试"提示词后，基线 run 20 一致性修订 **6/6 applied**，平均 84.44、通过 1/6；失败以占位模板残留（NPC/SAN）与真实语义矛盾为主；
  - active run 21 因 6 样本噪声过大、根因尚未修复已人工停止（只产生 2 条真实用量记录，用于验证用量账本）；不再盲目重跑，转入 gate/交互/动态分支演进（见第十节）。


## 十、故事质量门禁、交互简化与动态分支演进（2026-12-28 合并）

> 完整计划与评测细则见 `docs/memory/2026-12-28_story_quality_and_interaction_evolution_plan.md`。
> 本节是当前演进计划的正式修订：故事生成质量治理不再靠重跑小样本抽奖，而是补齐
> 生成期确定性门禁、交互结构化与受控动态分支，并把分支 Agent 纳入评测与 Token 账本。

- **P0 确定性生成门禁**：门禁只约束事实具体性/引用可解析/结构闭合/状态一致，不限制题材与
  玩家行动；`case_facts`/NPC/SAN 占位值优先从 `gm_truth`/线索/节点派生，派生失败显式失败并
  定向重生成，禁止回落为"失踪者/核心现场"等通用模板；不放宽 rubric/硬门槛。
- **P1 房间交互简化**：回合输出升级为"短叙事 + 结构化交互块（2–4 个短动作，点击直接执行）
  + 始终可自由输入"；ActionOptionAgent 输入纳入可见节点/线索/NPC/道具/检定状态；双前端
  同步，普通回合不写成长环境铺陈。
- **P2 动态分支（正式采纳"分支委派"方案）**：
  - 触发与基础设施：确定性离题/无 link 触发、上下文快照（按可见性裁剪）、分支 overlay、
    返回锚点、预算上限、进出/返回摘要事件与回放；
  - P2a 分支节点计划器复用现有 GM 管线；P2b 分支 Agent 临时接管分支推进并**挂起**主线
    Agent，退出后以分支摘要**恢复**原 Agent 与主线状态；
  - **明确否决**"永久抛弃原 Agent 及上下文"的全局替换形态。
- **分支 Agent 纳入评测（`branch_agent`）**：
  - 注册独立 Agent 主体 `branch_agent`（与 host/story/ai_player/character agent 同级）；
  - 确定性硬门槛：`branch.exit_missing` / `branch.core_mutation` / `branch.fact_unauthorized` /
    `branch.secret_leak` / `branch.visibility_violation` / `branch.state_loss` /
    `branch.budget_exceeded` / `branch.audit_missing`；
  - LLM rubric 维度：分支合理性、主角能动性、交互简洁度、返回衔接、一致性、风格一致、信息边界；
  - 离线回放 + 线上抽样评测进入叙事质量中台/`narrative_quality_job`，结果与脱敏经验回流飞轮，
    评测及飞轮报告增加 `branch_agent` 维度与硬门槛失败码。
- **分支 Agent 纳入 Token 用量监测**：
  - 全部真实模型调用走统一 `llm_usage_service.record_llm_usage`；用途区分
    `branch_agent:plan` / `branch_agent:narrate` / `branch_agent:summary`；
  - 独立分支房间归属 `ref_type=dynamic_branch`、`ref_id=branch_id`、`room_id`；回归/评测内
    分支保留外层 run/eval ref，metadata 写 `branch_id/anchor_node_id/branch_depth/branch_turn`；
  - 分支报告增加 `llm_usage`（阶段/分支级 token、成本、延迟），配置分支级 token/调用/回合预算，
    超预算强制尝试返回主线并记录 `branch.token_budget_exceeded`；
  - 通过 `GET /api/v1/quality-platform/llm-usage` 按 purpose/ref 查询，并在验收中对比分支额外
    token/成本。
- **统一 LLM 用量账本（已实现，见 `docs/memory/2026-12-28_llm_usage_ledger.md`）**：
  - 迁移 `0036_llm_usage_records` 与 `llm_usage_record` 表；已接入全部现有 LLM/embedding
    调用点（故事生成/一致性/评测/改写/标题/道具/暗线/AI 玩家/角色 Agent/GM 客户端/embedding）；
  - 回归结果新增 `result.llm_usage` 与逐样本 `sample.llm_usage`；全量测试 1083 passed。

- **P0/P1/P2 实施状态（2026-12-28，评测前）**：
  - P0 生成门禁 `story_generation_gate.py` + 阶段延迟富化修复已落地；
  - P1 结构化交互块/可见状态行动建议/双前端一键执行已落地；
  - P2 动态分支 Agent（`dynamic_branch_service.py`、`domain/dynamic_branch.py`、`materialize_branch_nodes`、
    挂起/恢复、确定性离题触发、Token 预算与 `branch_agent:plan` 用量入账）已落地；
  - P3 分支评测 rubric/用例/飞轮与真实模型验收按要求暂缓。详见
    `docs/memory/2026-12-28_story_quality_and_interaction_evolution_plan.md` 第七节。
