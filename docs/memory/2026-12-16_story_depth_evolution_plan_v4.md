# 故事深度与长程一致性演进计划 v4（2026-12-16）

> 范围：吸收“结构化流程替代模型硬想、分层文档、滚动规划、事件图、角色弧光、伏笔台账、Fabula/Syuzhet、生成后审查修订、分层 Prompt、rubric 评测”等实践，提升生成式故事的**厚度、完整度与长程一致性**。  
> **明确不做**：跨局记忆、跨会话战役、多局复玩/可复玩产品化。  
> 非目标：不把实时 TRPG 回合改造成 260 章长篇连载；长篇状态机只服务准备/生成阶段，实时回合继续保持轻量、状态/工具权威、LLM 只提议与叙事。  
> 原则：结构化流程优先于“提示词写深一点”；LLM 语义判断不被固定模板强行覆盖；硬事实/状态由确定性层校验；验收使用新房间 + 真实模型 `deepseek-flash`，mock 只用于链路测试；不 `git push`。

## 一、当前基线（已有可复用底座）

| 参考实践 | 当前已有 | 主要缺口 |
| --- | --- | --- |
| 结构化 SSOT / 分层文档 | `StoryBlueprint` 六阶段（theme→world→characters→outline→scene_cards→prose）、`run_sheet` 投影、`story_ledgers` 四本账、`narrative_keyframe`、`story_truth.gm_truth` | 角色档案仍是“功能字段”（目标/知识/秘密），缺欲望—恐惧—伪装—弧线；缺序列层与场景特定角色简报；缺预期待入/离开值 |
| 事件图与因果规划 | `story_graph` 节点/条件/分支/结局、`case_facts.causal_chain`、`narrative_signals` 冲突元组 | 只有故事节点图，缺“时间—因果—角色关系”事件图；缺欲望→冲突→事件的可执行链 |
| 滚动规划 | 分层 LLM 六阶段生成、`StoryStageLLM` 白名单合并、阶段重试、阶段失败 fallback | 一次生成全图；长故事预算固定后一次写完，没有“指南针+视野”式滚动展开 |
| Fabula/Syuzhet | 实时 `perspective_keyframe`、NPC 知识分层/信任、暗线隔离、失败禁泄 | 生成阶段没有先按时间线做角色有限认知模拟，再重排为叙事节点；提前剧透/全知视角风险仍靠约束兜底 |
| 伏笔生命周期 | `foreshadowing_ledger` 派生列表、伏笔审计、`hook_events` | 缺显式伏笔 ID/层级/生命周期/期望回收节点/超期预警；场景计划没有强制标注“埋设/推进/揭开”操作 |
| 角色厚度与弧光 | 2 名生成 NPC + relations/knowledge_tiers/reluctance/truth_ref；玩家钩子进入故事；P2 红鲱鱼与主题化结局 | 缺角色欲望/恐惧/矛盾/口癖/伪装/分卷（或分幕）弧光；缺场景级“不能说出口的压抑情绪”；缺角色有限视角的阶段化模拟 |
| 生成后审查与修订 | `NarrationValidator`、`NarrationGuard`、四本账审计、`story_graph.normalize_generated_outline`、软检查/一次修订 | 生成阶段缺“一致性检查→深度评审→去 AI 腔→节奏审查→硬校验”的强制循环；评审结果未回写蓝图 |
| Prompt 分层 | 按 phase/规则集动态裁剪工具与阶段指令；`StoryStageLLM` 分阶段；`openai_compat` 场景关键帧 | 规则仍集中拼装；缺冲突优先级表与 RTCO 模板；缺按环节只加载必要规则、prompt token 预算回归 |
| 评测 | `story_eval` 硬门槛、`story_quant_metrics`、`narrative_depth_report`、真实模型新房间 S/M/L 验收 | 缺面向“深度”的显式 rubric 与自动检查清单；缺“长篇生成质量随进度衰减”的分段观测 |

## 二、目标架构

### 2.1 结构化故事架构（SSOT 扩展）

在 `StoryBlueprint` 现有六阶段内扩展字段，不破坏旧模组/旧房间投影与兼容：

1. **theme 阶段增加**
   - `controlling_idea`：主题命题（故事到底在讨论什么价值冲突）；
   - `dramatic_question`：核心戏剧问题；
   - `tone_constraints`：风格/禁忌/内容评级约束。
2. **world 阶段增加**
   - `world_facts`：硬世界事实（不变量）；
   - `locations` / `timeline_anchors` / `factions`（可选，按标签生成）；
   - `information_boundaries`：各角色/阵营初始可知边界。
3. **characters 阶段增加角色档案**
   - `public_identity` / `hidden_identity`；
   - `traits`（3–5 个）；
   - `desire`（最想要什么/为什么）；
   - `fear`（核心恐惧）、`flaw`（致命弱点）、`belief`（信念基石）、`mask`（外在伪装）；
   - `voice`（口癖/语言指纹/声线卡）；
   - `secret`（与 `gm_truth` 绑定）；
   - `arc`：`start_state → turning_point → end_state`，按幕/序列拆分；
   - `knowledge_tiers` / `reluctance` / `relations`（沿用 P2 基础版）；
   - `suppressed_pressure`：场景简报中“不能直接说出口的情绪/潜台词”。
4. **outline 阶段增加事件图与计划**
   - `event_graph`：节点含 `id / time / location / actors / action / cause_ids / effect_ids / knowledge_effect / foreshadow_refs / status`；
   - `desire_conflict_events`：每条主事件带 `desire → conflict → event` 链；
   - `acts` / `sequences`：故事→幕→序列→场景层级，每层标注进入值/离开值（如“信任度/危险度/真相认知”）；
   - `character_arcs`：分幕弧光里程碑；
   - `foreshadowing_plan`：本故事要埋设/推进/揭开的伏笔操作清单。
5. **scene_cards 阶段增加场景计划**
   - 每个节点/场景的 `scene_goal`、`conflict`、`entering_value → leaving_value`；
   - `character_briefs`：编译后的场景特定简报（当前目标、已知信息、隐瞒信息、不能明说的情绪、口吻）；
   - `foreshadow_ops`：显式 `plant / advance / reveal / drop`；
   - `information_allowed` / `information_forbidden`：本场景允许/禁止揭示；
   - `beats` 与 `scene_pressure` 对齐。
6. **prose 阶段**：保持短篇实时故事 `short_form_run` 跳过/可选草稿；长文草稿只在准备阶段，不进实时回合限制。

### 2.2 事件图与 Fabula/Syuzhet 生成

分两段生成，解决“全知视角/提前剧透/角色知道不该知道的事”：

- **Fabula（时间线模拟）**：每个事件按时间顺序展开；每个角色 Agent 只能看到 `information_boundaries` 内信息，输出“角色行动意图 + 知识变化 + 关系变化”。
- **Syuzhet（叙事重排）**：把时间线事件重排成故事节点/分支/场景卡，生成节点 `links`、线索释放顺序与结局条件；禁止把未来事件的知识写进早期场景的允许信息。
- 一致性检查器在事件图阶段先跑：
  - 因果边无 orphan、无未来知识倒灌；
  - 事件时间单调；
  - 角色在场/位置可行；
  - 角色动机与欲望—冲突链一致。

### 2.3 分层 + 滚动规划（指南针 + 视野）

- **指南针（不变）**：主题、世界硬事实、角色档案与弧线终点、主要结局约束、伏笔总表。
- **视野（滚动展开）**：一次只展开当前幕/序列+下一幕/序列的场景计划；
  - 写当前序列前，检索并注入相关伏笔、角色当前状态、关系变化摘要；
  - 完成当前序列后更新四本账与角色快照，再展开下一序列；
  - 每个序列有独立阶段校验，缺上游产物不启动下一阶段。
- 对当前 30–60 分钟单局：保留现有节点预算上限，滚动规划只决定**幕/序列级展开与场景厚度**，不无限扩节点。

### 2.4 伏笔台账（显式生命周期）

将现有派生 `foreshadowing_ledger` 升级为显式记录：

```text
foreshadow_id
content / hint_level
tier: strategic | tactical
setup_node / setup_turn
expected_payoff_node / expected_payoff_act
status: planned | planted | building | paid | dropped
linked_characters / linked_clues / linked_conclusions
weight: light | heavy
plant_count / advance_count / payoff_count
```

规则：
- 每个场景计划必须显式标注伏笔操作（plant/advance/reveal/drop）；
- 生成/播放前上下文高亮未回收伏笔，并在规划中给出回收计划；
- 超期预警阈值配置化（实时局按节点进度/分钟，长文按章节进度），超期只提示/诊断，不硬改已发生事实；
- 指标：`foreshadow_planted`、`foreshadow_paid`、`foreshadow_overdue`、`foreshadow_dropped`、`unresolved_rate`；目标未回收率 ≤5%（超期预警阈值可配置）。

### 2.5 角色弧光与场景简报

- 角色卡字段见 2.1；确定性检查：
  - 每个主要 NPC/玩家角色有 `desire/fear/flaw/voice/arc`（允许旧预设 fallback 生成空但标记缺失）；
  - 弧光阶段与当前幕匹配；
  - 角色知识只能来自 `knowledge_tiers` / 已发现线索 / 关系可见性。
- 场景简报编译器：从角色档案 + 当前事件 + 关系状态 + 压抑情绪编译出场景级简报，进入 `scene_card`/关键帧/叙事上下文；实时回合只注入当前场景相关简报，避免堆全文。

### 2.6 Prompt 分层与冲突优先级

拆成按环节/阶段加载的模板（RTCO：Role / Task / Context / Output）：

- 生成阶段：theme / world / characters / outline / scene_cards / prose；
- 实时阶段：plan / narrate / ending / perspective / keepers；
- 只加载当前环节规则，禁止把全量规则塞进每次 prompt；工具与阶段指令继续按规则集实际工具目录裁剪。

**冲突优先级表（自上而下）**：
1. 已发生事件/已写正文事实；
2. 世界硬约束；
3. 项目边界锁定（安全/内容评级/不可覆写规则）；
4. 当前场景蓝图/目标；
5. 角色当前状态/知识边界；
6. 弧线/序列规划；
7. 写作设置（时长/节奏/压力）；
8. 文风偏好。

程序侧对每个 LLM 阶段输出做 JSON schema/白名单/引用完整性校验，不信任模型自报格式。

### 2.7 生成后审查与迭代修订循环

固定流水线（每场景/阶段缺上一环不进入下一环）：

```text
更新四本账/角色快照
→ 确定性一致性检查（时间线、在场、因果、知识泄露、线索来源、证据组、结局可达、伏笔状态）
→ 深度评审（主题一致性、人物深度、欲望—冲突—事件、弧光、对话潜台词）
→ 风格/AI 痕迹校准（去模板句、去解释腔、口吻一致）
→ 节奏审查（拍数/压力/场景切换）
→ 硬校验 + 蓝图投影漂移检查
→ 仅对评审问题做有界修订（默认 1 次，记录 issue 与修订差异，不覆写已确认事实）
```

- 硬失败阻断进入下一阶段；软问题记录 issue 并触发可选一次修订；
- 修订不得改写已确认事实/状态/物品/线索/时钟；生成期只改蓝图阶段内容，运行期只走工具落库；
- 记录 `review_issues`、`revision_count`、`revision_diff` 供回归。

### 2.8 评测与 rubric

- 确定性硬指标纳入 `story_eval` / `story_gates`：
  - 结构/引用：事件图无 orphan、角色在场、因果链完整、蓝图投影无漂移、guards pass；
  - 内容深度：角色档案完整率、弧光覆盖、欲望—冲突—事件覆盖率、场景简报覆盖、伏笔埋设/回收/超期、NPC 关系边、误导线索与独立证据组、主题轴覆盖；
  - 运行时：`required_fact_recall_avg`、`clue_source_visibility_avg`、`narrative_depth`、无知识泄露/无未发现线索提前揭示。
- 软维度用显式 rubric 检查清单（映射 WebNovelBench/DramaBench/PKU 维度，但不依赖外部服务）：
  - 主题一致性、人物真实性与演化、心理深度、逻辑一致性、冲突处理、节奏、文风与 AI 痕迹；
  - 当前为诊断/对比，不冒充已校准人工评分；用户已跳过人工盲评，不改硬门槛。
- 分段观测：把故事按前/中/后段切分，检查“高开低走”退化（人物深度、伏笔回收、连贯性是否随进度下降）。

## 三、分阶段实施路线

### Phase D0：基线与兼容（0.5–1 天）

- 固化新增字段 schema 与旧模组 fallback：`controlling_idea / character_profiles / event_graph / acts / scene_plan / foreshadowing_records` 对旧 run_sheet 可缺省；
- `StoryBlueprint` 阶段白名单/投影/漂移/gates 兼容旧数据；
- 建立 `story_depth_report` 基线指标（角色档案完整率、事件图覆盖、伏笔状态、弧光覆盖、分段一致性）；
- 回归：全量测试不退化、分层检查 PASS。

### Phase D1：结构化角色、事件图与场景计划（P0，2–3 天）

- 扩展 `story_generator_service` 生成：至少主要 NPC + 玩家角色档案、事件图、欲望→冲突→事件、幕/序列与场景计划；
- `characters` / `outline` / `scene_cards` 分层 LLM prompt 输出新字段；确定性 fallback 生成最小完整版；
- `story_graph.normalize_generated_outline` 增补引用/可满足性归一；
- 场景简报编译器接入生成期 `scene_card` 与运行期关键帧（按场景/角色裁剪，不堆全文）；
- 测试：schema/投影/旧数据兼容/确定性指标；
- 验收：真实模型新房间 30/45 分钟各 1 个不同题材，检查角色档案/事件图/场景简报/双 NPC 关系/gates；逐回合阅读 GM 回复。

### Phase D2：滚动规划 + Fabula/Syuzhet（P0/P1，2–3 天）

- 实现“指南针 + 视野”滚动规划：只展开当前+下一幕/序列；每段完成后更新四本账与角色快照，再展开下一段；
- 实现 Fabula 时间线事件模拟（角色有限认知）→ Syuzhet 叙事重排，输出节点/线索/场景卡；
- 一致性检查器前置：时间单调、因果边完整、角色在场/知识边界、未来信息不泄漏；
- 指标：事件图覆盖率、knowledge_leak=0、early_spoiler=0、单局路径节点与场景简报覆盖；
- 验收：45/60 分钟新房间真实模型生成 + 对局；对比 D1 的故事厚度与一致性指标。

### Phase D3：伏笔台账显式化 + Prompt 分层（P1，1–2 天）

- 伏笔记录 schema、生命周期、场景计划强制 `foreshadow_ops`、上下文高亮未回收伏笔、超期预警与指标；
- 实时 plan/narrate/ending 与生成各阶段拆分 RTCO 模板、规则按环节加载、冲突优先级表写入统一常量；
- 加 prompt token/规则加载审计，确保不增反降；
- 测试：伏笔生命周期状态机、场景必填操作校验、超期预警、prompt 裁剪回归。

### Phase D4：生成后审查 + 有界修订 + 深度 rubric（P1/P2，2–3 天）

- 新增 `story_review_service`（确定性检查 + 可选 LLM 深度评审 + 有界修订）；
- 评审输出 issue 列表、修订 diff、revision_count；硬失败阻断、软 issue 只一次修订；
- 深度 rubric 检查清单与分段观测接入 `story_eval`；
- 真实模型新房间验收 T0/S/M/L（30/45/60 分钟）并逐回合阅读 GM 回复；记录模型、场景、关键输出、指标与未通过项。

### Phase D5：长故事验收与性能收尾（P2，1–2 天）

- 新房间 M/L 局真实模型验收（不复用房间），验证滚动规划/伏笔/角色弧光/审查循环；
- 分层生成延迟：阶段缓存/异步准备/默认模式策略评估（当前默认关闭）；
- 固化 v4 验收记录与后续 gap 清单。

## 四、验收指标与门槛（建议初值）

| 类别 | 指标 | 初值/门槛 |
| --- | --- | --- |
| 结构 | 蓝图校验 error = 0；投影漂移（忽略 runtime recovery/dynamic） = 0 | 硬门槛 |
| 结构 | 事件图 orphan = 0；因果边缺失 = 0；角色不在场/时间倒流 = 0 | 硬门槛 |
| 角色 | 主要 NPC 角色档案完整率 ≥ 0.8；voice/desire/fear/flaw/arc 覆盖；至少 2 名关联 NPC | 诊断→P1 门槛 |
| 欲望—冲突 | 主要场景 `desire_conflict_events` 覆盖率 ≥ 0.8 | 诊断→P1 门槛 |
| 伏笔 | 计划中伏笔均有 plant；未回收率 ≤ 5%；超期预警可追踪 | 诊断→P1 告警 |
| 知识边界 | 提前泄露/越权知识事件 = 0（确定性检查 + 现有禁泄） | 硬门槛 |
| 运行时 | `required_fact_recall_avg` ≥ 0.95；`clue_source_visibility_avg` 记录；无可见工具错误；单检定/单 AI 消息门槛保持 | 硬门槛 |
| 内容深度 | narrative_depth：npc_count≥2、relation_edges≥2、knowledge_tiers≥2、misleading_clue≥1、max_evidence_groups≥2、theme_axis≥4 | 检查项 |
| 质量 rubric | 主题/人物/逻辑/节奏/文风诊断分项；按前中后分段检查退化 | 软指标，不冒充人工校准 |
| 性能 | 分层生成仍为 opt-in？阶段耗时与 token 预算记录；默认开局不显著变慢 | 观察 |

## 五、风险与防线

- **不破坏 preset 模组**：旧 run_sheet 缺新字段时走 fallback/空字段，不强制新字段改变既有模组行为。
- **不把控制信号变成新硬锁**：滚动规划/弧光/伏笔/评审是引导与诊断，玩家偏离时允许重规划；不覆写已确认事实。
- **不发生 LLM 语义覆盖**：角色/主题/伏笔内容来自 LLM 或数据表；程序只校验结构、引用、硬事实与阈值。
- **控制成本与延迟**：滚动规划与审查循环有阶段缓存/上限；避免每回合重复全文；实时回合保持轻量。
- **真实模型失败如实记录**：不静默回退 mock；新房间验收未通过时记录失败项，不宣称完成。
- **不做项不偷渡**：跨局记忆、可复玩/多局战役不进入 v4 范围。

## 六、一句话执行清单

1. 先把六件套变成可校验 schema：控制性思想、世界事实、角色档案、情节主干/高潮、序列结构、场景计划；
2. 角色档案加入欲望—恐惧—弱点—伪装—声线—分幕弧光，场景计划加入“不能明说的压抑情绪”；
3. 用事件图 + 欲望→冲突→事件驱动场景，而不是只用 `case_facts` 派生节点；
4. 生成从“一次写全图”改为“指南针 + 视野”滚动规划；
5. 生成前先 Fabula（角色有限认知时间线）再 Syuzhet（叙事重排），用确定性检查器防提前泄密；
6. 伏笔独立状态机 + 场景显式操作 + 超期预警；
7. Prompt 按环节分层，统一冲突优先级表，程序校验输出格式；
8. 生成后强制执行一致性检查 → 深度评审 → 去 AI 痕迹 → 节奏审查 → 硬校验，且只做有界修订；
9. 用确定性指标 + 显式 rubric 做回归与分段观测；
10. 全部验收用新房间和真实模型 `deepseek-flash`，逐回合读 GM 回复，不用 mock 代替交付结果。

## 七、执行状态（2026-12-16，D0/D1 已落地）

### 已完成

- 新增 `app/domain/story_depth.py`：
  - `enrich_character_profile` / `build_protagonist_profile`：补全角色档案字段（public/hidden identity、traits、desire、fear、flaw、belief、mask、voice、分幕 arc、suppressed_pressure、truth_ref）；
  - `build_world_facts` / `build_information_boundaries`；
  - `build_acts_and_sequences`：按节点层级生成 sequences 与 acts，含 entering_value/leaving_value；
  - `build_event_graph`：按节点/链接生成事件节点、因果边、knowledge_effect、foreshadow_refs；
  - `build_event_graph` 同时生成 `desire_conflict_events`（欲望→冲突→事件）；
  - `build_foreshadowing_records` / `build_foreshadowing_plan`：伏笔显式记录、生命周期字段、每节点 plant/advance/reveal 操作；
  - `compile_scene_character_briefs` 与 `ensure_story_depth`：场景目标、冲突、进入/离开值、角色场景简报、伏笔操作、允许/禁止揭示信息；
  - `story_depth_report`：确定性深度指标。
- `StoryGeneratorService.generate` 输出并归一完整深度结构；`StoryBlueprint` 六阶段键与 `StoryStageLLM` 字段/指令已扩展；`normalize_generated_outline` 对 LLM 大纲补齐缺失深度字段并保持幂等。
- 运行期上下文：`ContextService` 的 `story_bible` 注入 `controlling_idea / dramatic_question / world_facts / protagonist_profile`；`scene_keyframe` 注入 `character_briefs`；`openai_compat` 关键帧渲染包含“场景角色简报”。
- 评测：`story_eval_service.room_report.observed` 增加 `story_depth`（沿用 `story_depth_report`）；`narrative_depth_report` 保留。
- 兼容：旧 preset 模组/旧 run_sheet 不走强制新字段；蓝图投影/漂移与 `validate_blueprint` 通过。

### 验证

- 单测/集成：新增 `tests/test_story_depth_architecture.py`（6 个测试）覆盖角色档案/弧光、事件图/欲望冲突、幕/序列、场景简报、伏笔记录/操作、蓝图往返与漂移、分层大纲补齐、上下文与 `story_eval` 注入。
- 全量测试：**848 passed**；分层检查 **PASS**（11 层 / 128 app 模块 / 0 未归属）。
- 真实模型新房间验收（`data/gen_eval_20261216_story_depth2.db`，`deepseek-flash`，海洋/调查/黑暗，30 分钟）：
  - 标题《旧矿区没有最后一封信》；
  - `story_depth`：controlling_idea/dramatic_question 均存在、world_facts=6、information_boundaries=3、character_profile_complete_rate=1.0（3 个角色）、character_arc_count=3、acts=3、sequences=3、event_graph_count=3、event_graph_node_coverage=1.0、event_graph_orphans=0、desire_conflict_coverage=1.0、scene_plan_coverage=1.0、foreshadowing_record_count=4；
  - 上下文实际注入 controlling_idea、dramatic_question、world_facts、protagonist_profile、当前场景目标与 2 份角色简报（关键帧同样包含 2 份）；
  - 真实行动 1 回合 GM 叙事自然使用现场痕迹并让知情者说出线索，`story_eval pass`、`story_gates pass`。
  - 产物：`data/golden/eval/story_depth_acceptance_20261216.json`、`story_depth_20261216_golden/eval/gates.json`、`scripts/story_depth_acceptance.py`。

### 下一步（D2/D3）

- D2：滚动规划（指南针+视野）、Fabula/Syuzhet 双阶段模拟与一致性检查器；
- D3：伏笔台账运行期状态流转/超期预警、Prompt 分层与冲突优先级表；
- D4：生成后审查+有界修订+rubric 检查清单；D5：长局/性能收尾。

## 八、D2/D3 进展（2026-12-16）

### D2 已落地

- 新增 `app/domain/story_planning.py`：
  - `build_compass`：指南针（控制性思想、戏剧问题、案件锚点、世界硬事实 ID、角色欲望/恐惧/弧线终点、结局约束、伏笔总表）；
  - `build_rolling_plan`：指南针+视野滚动规划，默认每波 2 个序列，记录每波 horizon、已展开节点、线索/伏笔台账快照与下一序列预览；
  - `build_fabula`：按因果/时间顺序模拟事件，每个角色视角只含有限认知（party 禁止 gm_truth/wf_cause/wf_motive；NPC 按知识分层 + 禁止 gm_truth/secret 原文）；
  - `build_syuzhet`：把 Fabula 按节点链接重排为叙事顺序，标注每节点 `knowledge_gate`、`foreshadow_ops`、scene_goal；
  - `check_story_consistency`：确定性检查事件图覆盖/因果引用、时间线顺序、知识泄露、未来线索倒灌、伏笔 plant/reveal 顺序、角色档案与场景计划；
  - `story_planning_report` 汇总滚动波数、Fabula 事件/视角数、Syuzhet 条目与一致性结果。
- `StoryGeneratorService`、`normalize_generated_outline`、分层 `StoryStageLLM` outline 阶段、`StoryBlueprint`（OUTLINE_KEYS）、`story_eval`（ordered observed `story_planning`）均已接入。
- 新增测试 `tests/test_story_planning_architecture.py`（5 个测试）。

### D3 已落地

- 新增 `app/domain/story_foreshadow.py`：
  - 运行期伏笔状态机：`planned → planted → building → paid / dropped / overdue`；
  - `apply_foreshadow_ops` 消费场景 `foreshadow_ops`（plant/advance/reveal/drop），reveal 未满足关联结论/线索时进入 deferred，不提前回收；
  - `mark_foreshadow_paid_for_conclusions`：形成关联结论时 `foreshadow.paid_off`；
  - `mark_foreshadow_paid_for_hook`：玩家用 `hook_action` 处理钩子时回收对应伏笔；
  - `check_foreshadow_overdue`：到达/越过 expected_payoff_node 仍未回收时标记 overdue 并发 `foreshadow.overdue`；
  - `foreshadow_context_summary`：只给 GM 上下文未回收伏笔摘要（来自 `story_bible.open_foreshadowing`）。
- `tools/registry.py` 的 `resolve_node` / `form_conclusion` / `hook_action` 已写入/保存伏笔状态与事件；`story_eval` 输出 `foreshadowing_lifecycle`。
- 新增 `app/domain/prompt_layers.py`：统一 `CONFLICT_PRIORITY` 冲突优先级表、`render_conflict_priority`、`render_rtco`；`openai_compat` 系统提示增加 `conflict_priority` 段，分层故事生成系统提示使用 RTCO 模板。
- 新增测试 `tests/test_story_foreshadowing_lifecycle.py`（3 个测试）。

### 验证与验收

- 全量测试：**856 passed**；分层检查 **PASS**（11 层 / 131 app 模块 / 0 未归属）。
- 真实模型新房间验收（`data/gen_eval_20261216_story_depth3.db`，`deepseek-flash`，30 分钟海洋/调查/黑暗）：
  - 标题《没有人记得的线索》；
  - `story_planning`：compass 存在、rolling_plan 2 波/每波 2 序列/complete=true、Fabula 事件 4/角色视角 12、Syuzhet 4 条目、`consistency_ok=true`、error=0、warning=0；
  - 真实行动 1 回合，`story_eval pass`、`story_gates pass`；伏笔记录处于 planned（该节点为多拍节点，单回合尚未完成结算，未到 plant/reveal 时点）。
  - 产物：`data/golden/eval/story_depth_acceptance_20261216.json`、`story_depth_20261216_golden/eval/gates.json`。

### 下一步（D4/D5）

- D4：生成后审查服务（确定性一致性 + 可选 LLM 深度评审 + 有界修订 + 深度 rubric 清单/分段退化观测）；
- D5：长局真实模型验收与分层生成延迟收尾。

## 九、D4 进展（2026-12-16）

### 已落地：生成后审查 + 有界修订 + 深度 rubric

- 新增 `app/application/story_review_service.py`：
  - `StoryReviewService.deterministic_issues`：
    - 复用 `check_story_consistency`（时间线/因果/知识边界/伏笔顺序/场景计划）；
    - 复用 `story_depth_report`（主题、角色档案、事件图覆盖、欲望冲突、场景计划、伏笔记录）；
    - 风格/AI 痕迹：重复线索、模板占位符、句首模板化、AI 腔短语；
    - 节奏：压力档位单一、beats 非法、后段计划退化；
  - `review_story`：输出 `ok/issues/error_count/warning_count/rubric/segmented_quality/llm_review_used`；
    - rubric 维度：theme / characters / plot / pacing / style / foreshadowing / knowledge / consistency / llm；
  - `_llm_review_issues`：可选 LLM 深度评审（通过可注入 callable；只产生软 warning，不替代确定性硬门槛）；
  - `review_and_revise_story`：
    - 有界修订（默认最多 1 次），先确定性刷新派生结构，再可选应用 LLM 修订；
    - `NARRATIVE_PROFILE_FIELDS` 白名单（控制性主题、戏剧问题、NPC 的 desire/fear/flaw/mask/voice/arc/suppressed_pressure 等）；
    - 核心快照保护：`case_facts`、`gm_truth`、节点 ID/链接拓扑、线索/结局 ID、NPC 秘密/知识/知识分层/关系必须不变；违反则拒绝修订；
    - 记录 `revisions`（attempt/status/issues/changed_keys/llm_status/remaining_issue_codes）与 `revision_count`；
  - `segmented_quality_report`：前/中/后段节点数、线索数、事件数、场景计划完整率、角色简报数、伏笔操作数，检测后段退化（高开低走）。
- 已接入：
  - `StoryGeneratorService.generate` 生成后自动执行审查/有界修订并写入 `story_review`；
  - `generate_layered_story` 最终投影后同样执行审查；
  - `check_projection_drift` 将 `story_review` 视为诊断元数据，不参与蓝图漂移；
  - `story_eval.room_report.observed.story_review` 输出摘要；
  - 配置 `STORY_REVIEW_LLM_ENABLED=false`（默认只确定性审查）。

### 验证与验收

- 新增测试 `tests/test_story_review_architecture.py`（5 个测试）：确定性审查、问题识别、派生结构修复、LLM 软评审/白名单修订/核心快照保护、分段观测与 eval 摘要。
- 全量测试：**861 passed**；分层检查 **PASS**（11 层 / 132 app 模块 / 0 未归属）。
- 真实模型新房间验收（`data/gen_eval_20261216_story_depth4.db`，`deepseek-flash`，30 分钟海洋/调查/黑暗）：
  - 标题《旧矿区的最后一封信》；
  - `story_review.ok=true`、error=0、warning=0、revision_count=0、core_snapshot_protected=true；
  - rubric 全部 pass（theme/characters/plot/pacing/style/foreshadowing/knowledge/consistency/llm）；
  - segmented_quality：front/middle/back 场景计划完整率均 1.0，无退化标记；
  - `story_planning`：compass 存在、rolling_plan 2 波/complete=true、Fabula 3 事件/9 视角、Syuzhet 3 条目、consistency_ok=true；
  - 真实行动 1 回合，`story_eval pass`、`story_gates pass`。
  - 产物：`data/golden/eval/story_depth_acceptance_20261216.json`、`story_depth_20261216_golden/eval/gates.json`。

### 下一步（D5）

- 长局 M/L 新房间真实模型验收（多幕/多序列、审查循环、伏笔 plant/paid/overdue）；
- 分层生成延迟与阶段缓存/默认模式策略收尾；
- 汇总 v4 验收结论与剩余 gap。

## 十、D5 长局验收与 v4 收尾（2026-12-16）

### 45 分钟长局真实模型验收

- 新库：`data/gen_eval_20261216_v4_long.db`，新房间 1，真实模型 `deepseek-flash`，45 分钟海洋/调查/黑暗，角色记者。
- 故事标题：《盐碱滩的证词》。
- 生成后结构：
  - `story_planning`：compass 存在、rolling_plan 4 波/每波 2 序列/complete=true、Fabula 10 事件/30 角色视角、Syuzhet 10 条目、`consistency_ok=true`（0 error / 0 warning）；
  - `story_review`：ok=true、0 error / 0 warning、revision_count=0；
  - 最终 `story_depth`：角色档案完整率 1.0（3 角色）、character_arc 3、acts 3、sequences 8、event_graph 10、event_graph_node_coverage 1.0、event_graph_orphans 0、desire_conflict_coverage 1.0、scene_plan_coverage 1.0、foreshadowing_records 4。
- 对局结果：
  - 实际路径解决 8 个节点：`kn_01 / kn_02a / kn_03a / kn_04 / kn_05 / kn_06 / kn_07 / kn_08`；
  - 7 条线索；`ending_id=ending_escape`（离开，把事件留在身后）、`room.status=ended`；
  - 伏笔运行期状态：4 条均已 planted，3 条 paid_off，1 条 `fs_gm_truth` 因未形成真相结论 `linked_conclusion_missing` 延迟未回收，在 `kn_08` 后被标记 `overdue`（无虚假 paid）；`foreshadow.overdue`、`foreshadow.paid_off`、`foreshadow.planted` 事件链路实际跑通；
  - `story_eval pass`、`story_gates pass`、`required_fact_recall_avg=1.0`、`clue_source_visibility_avg=1.0`。
- 诚实备注：验收脚本最初在终局误选了前置条件未满足的 `seal` 路线，导致 8 次重复等待；之后脚本改为只从 `available_ending_choices` 选择可用路线，并通过可用路线 `leave` 完成结局。该重复是验收脚本问题，不是运行时故障；最终产物保留完整行动日志。
- 产物：`data/golden/eval/story_longform_acceptance_20261216.json`、`story_longform_20261216_golden/eval/gates.json`、`scripts/story_longform_acceptance.py`。
- 回归：全量测试 **861 passed**；分层检查 **PASS**（11 层 / 132 app 模块 / 0 未归属）。

### v4 验收结论

- D0/D1：结构化主题/世界事实/角色档案与弧光/事件图/欲望冲突/幕序列/场景简报/伏笔记录已落地并真实模型验收；
- D2：滚动规划（指南针+视野）、Fabula/Syuzhet、确定性一致性检查已落地并真实模型验收；
- D3：伏笔运行期 plant/advance/reveal/overdue/paid 生命周期与 Prompt 冲突优先级/RTCO 分层已落地并真实长局验收；
- D4：确定性审查 + 9 维 rubric + 分段退化观测 + 有界修订 + 核心快照保护已落地并真实模型验收；
- D5：45 分钟长局新房间真实模型验收完成；
- 分层 LLM 生成仍保持默认关闭（opt-in）；既有 C-2 实测约 119–124s（prose 跳过），后续若要默认启用仍需阶段缓存/异步准备；本轮不改变默认开关策略。
- 未做且明确排除：跨局记忆、跨会话战役、可复玩/多局战役。

## 十一、补充真实模型测试（2026-12-16）

### 1. 分层 LLM 六阶段 + v4 深度结构真实模型验收

- 新库 `data/gen_eval_20261216_v4_layered2.db`，`STORY_PIPELINE_LLM_ENABLED=true`，`deepseek-flash`，新房间 30 分钟海洋/调查/黑暗。
- 结果：故事《潮线以下》，总耗时 166.65s；六阶段 theme/world/characters/outline/scene_cards/prose 全部 `ok`、attempts=1（prose 沿用跳过策略 1ms）；
- 深度结构：角色档案完整率 1.0、event_graph 4 / orphan 0、scene_plan_coverage 1.0、foreshadowing_records 4；planning：rolling 2 波 complete、Fabula 4 事件/12 视角、Syuzhet 4、consistency_ok=true；story_review ok=true；真实行动 1 回合无错误；
- 发现并修复：分层模型改了 theme/world/characters 后，最终 run_sheet 的 compass/rolling_plan 与 blueprint outline 投影不一致导致 gates fail；新增 `sync_outline_content_from_run_sheet` 在分层生成收尾同步 OUTLINE_KEYS 与阶段/蓝图哈希，复跑 `story_eval pass`、`story_gates pass`。
- 产物：`data/golden/eval/layered_depth_acceptance_20261216.json`、`layered_depth_20261216_golden/eval/gates.json`、`scripts/layered_depth_acceptance.py`。

### 2. 可选 LLM 深度评审真实模型测试

- 对《潮线以下》run_sheet 调用 `StoryReviewService.review_story(..., use_llm=True)`，真实 `deepseek-flash`；
- 首次 4096 max_tokens 因 reasoning 消耗出现空正文/无法解析 JSON；提高至 8192 后成功返回 8 条软 warning：
  1. `llm.duplicate_npc_function`：老周与林嫂作用雷同、回避句式相同；
  2. `llm.antagonist_absent`：罗七/阿顺没有 NPC 条目；
  3. `llm.protagonist_stake_missing`：调查者自身缺少欲望/恐惧/代价；
  4. `llm.prop_provenance_gap`：终局旧钥匙缺少前两幕埋设/来源；
  5. `llm.notebook_owner_unclear`：采访笔记本归属/获取路径不清；
  6. `llm.payoff_without_setup`：暗道敲击声 reveal 缺少前置 setup；
  7. `llm.tide_phase_ambiguity`：退潮/涨潮时间锚与 17:35 批注两夜未分清；
  8. `llm.info_overload_per_scene`：每幕必须事实与 foreshadow_ops 过密，高潮像选项清单。
- 这些是真实模型评审暴露的内容质量缺口，作为下一轮生成器改进输入；评审仅产生软 warning，不阻断现有生成。
- 产物：`data/golden/eval/llm_review_acceptance_20261216.json`。

### 3. 回归

- 全量测试 **861 passed**；分层检查 **PASS**（11 层 / 132 模块 / 0 未归属）。
