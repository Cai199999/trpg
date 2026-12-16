# 2026-12-15 平台基线与整合演进计划 v2

> 脱敏说明：本计划面向通用平台演进，具体故事名称、人物、地名、道具与剧情描述已抽象化，仅保留在内部基准故事记录与黄金集中。

## 状态与基线

- 基线日期：2026-12-15
- 分支：`feat/coc-3a-item-container`
- 最近提交：`4feaa3b`（暗线、终局与准备阶段体验完善；提交说明中的具体故事名不在此复述）
- 当前基准模组：预设故事模组（路径见黄金集 manifest `golden_story`）
- 全量测试：`681 passed`
- 当前平台范围：以当前工作树为准（包含本日已完成的边界、预设分级、确定性道具等改动）
- 相关文档：
  - 内容/体验问题计划：`2026-12-14_followup_evolution_plan.md`
  - 叙事引导与上下文计划：`2026-12-15_narrative_guidance_evolution_plan.md`
  - 确定性约束经验：`2026-12-15_deterministic_constraints_experience.md`
  - 预设故事测试输入：`2026-12-15_sleepless_castle_test_inputs.md`
  - 后续增量计划（2026-12-16，基于基准预设故事经验与量化，已脱敏）：`2026-12-16_story_agent_evolution_plan_v3.md`
- 本文目标：把“神经-符号架构 / 延迟与流式 / 记忆与 RAG / 多人调度 / 体验层”的新调研结果，与既有后续演进计划合并为单一基线演进路线；**先固化计划，不改代码**。

## 一、当前平台已有能力（基线）

### 1.1 顶层架构

当前平台已经是“**LLM 负责叙述，确定性引擎负责规则，状态外置**”的三层结构：

- **确定性层**：
  - 服务端掷骰与检定（d100、成功等级、SAN/HP/MP/幸运、奖励/惩罚骰）；
  - 角色卡快照、衍生属性、物品 `ItemInstance`（个人/公共、可见性、次数、效果）、场景 token/区域；
  - 节点/拍数/线索/结论/结局选择/flag/NPC 信任/世界时钟/事件流；
  - 工具参数 JSON Schema 校验，`use_item`、`share_item`、`discover_clue` 等有确定性归属/前置检查；
  - 同房间行动有进程内锁 + 数据库租约，防并发回合。
- **生成约束层**：
  - 每回合分 `plan`（只规划工具）与 `narrate`（只叙事）；
  - `ContextService` 组装 `story_bible`、当前节点、required_facts、scene_pressure、已发现线索/结论、角色卡、NPC 知识、背包/持有物、活动钩子；
  - CoC 守秘人契约、角色知识边界、暗线脱敏、`NarrationGuard`、`NarrationValidator`；
  - 可选 `SemanticReviewService`、`WorldChangeAuditService`。
- **叙事层**：
  - LLM 只输出 JSON（`narration` / `tool_calls`），不直接改数值；
  - 失败/代价由引擎结算后进入叙事；公开与私密代词隔离（“你们”/“你”）。

### 1.2 状态、事件与回放

- 状态外置：`room.state_json`、`run_sheet_json`、角色快照、场景、道具、`turn_snapshot`、`event` 事件表；
- 关键事件 append-only 记录（行动、检定、线索、节点、世界变化、暗线、道具）；
- 支持按房间事件序列补发 WebSocket、调试快照、agent trace、诊断报表；
- **尚无**：用户可用的整回合多版本 swipe、检查点回滚/分支、全回合事务批量回滚。

### 1.3 记忆与 RAG（当前实现）

已经做了轻量版本，不是完整向量 RAG：

- **工作记忆**：最近 12 条消息；最近 4 条全文、更早窗口压成短摘要；字符预算 3000；
- **结构化状态块**：数值、物品、线索、结论、flags、节点、NPC、场景每回合直接注入，不经过摘要；
- **滚动摘要**：`MemoryService` 每 8 轮用确定性规则生成 `memory.summary`（当前目标/已推进/已发现/最近摘录，≤1200 字），不调 LLM；上下文取最近 4 条，预算 600；
- **关键亮点**：关键节点解决、场景揭示写入 `memory.highlight`；上下文取最近 8 条，预算 400；
- **检索**：`RetrievalService` 对房间情节事件做中文 bigram + BM25 + 关键词/短语打分，动态 top_k（默认 4±1），指代查询补最近 2 条，单字兜底，字符预算 700，去重并脱敏；
- **隔离**：玩家视角排除 DM 频道；GM 视角排除其他玩家 solo/scene 事件；另有 `/recall` 回看接口；
- **未落地**：向量检索接口 `VectorRetriever` 仅占位，`retrieval_vector_enabled=False`；无跨局冷档案、无分类型检索、无独立三账/伏笔台账、无 LLM 语义摘要。

### 1.4 提示词、交互与多人

- 固定提示组成：base 系统提示 → 规则集提示 → 规则背景 → keeper 契约 → 工具目录 → 故事标签 → 阶段指令 → 场景压力 → 选择引导；用户 JSON 携带 world/story_bible/state/character/party/scene/messages/retrieval/required_facts/memory；
- 已有候选行动建议 `action_option_agent` 与结局选择 `choice_options`；
- 已有房间 WebSocket 事件推送、投票/准备/主持人模式、故事筹备、GM 辅助、暗线线程；
- **延迟/体验短板**：主对局叙事回合完成才推送，无逐句流式；SSE 仅角色 Agent 聊天使用；无预生成、模型分级路由、回合队列/Director、输入防抖、IC/OOC 显式分离、GM 每回合审批、Swipe/重生成。

### 1.5 本日已落地内容（基线包含）

- 开局角色知识边界与共同表面目标；
- 预设故事分级：完全预设（锁中途加入/自带卡、仅暴露可见性/难度/主持模式）与半预设；
- MySQL `item_instance.source_type` 扩容并迁移；
- 确定性物品/线索约束：`party_inventory`、`npcs[].items`、残页个人物品 + `requires_item` 检查、实时状态优先提示原则。

## 二、与目标参考设计的差距

| 维度 | 目标设计 | 当前差距 |
| --- | --- | --- |
| 状态权威 | 全部规则/物品/属性由确定性引擎裁决 | 已基本成立；需把前置检查继续扩展到更多动作与 flag/出口词表 |
| 回合写入 | 结构化提交通知 + 校验失败整批回滚 | 已有工具校验与 JSON 解析；无整回合事务回滚/闭集事件校验 |
| 记忆/RAG | 工作记忆/状态块/滚动摘要/冷档案按预算装配；分类型检索 | 有工作记忆、状态块、规则摘要、亮点、BM25；缺向量/分类型/冷档案/三账 |
| 延迟 | 首 token 300–600ms、可见首段 <2–3s、完整 5–10s | 主叙事无流式；每回合 2 次 LLM 调用起步；无预生成/分级路由/候选预热 |
| 多人调度 | Director/队列/防抖/IC-OOC/发言权 | 有并发锁与可见性隔离；无统一回合队列/Director/防抖 |
| 叙事引导 | 口音锚点、场景关键帧、伏笔台账、生成后修订 | 有故事圣经/节点/required_facts/暗线护栏；缺口音锚点、关键帧、台账、修订闭环 |
| 内容完成度 | 机制来源、SAN 表、终局时机前置、时长节奏 | 仍有 12-14 计划中的 P0/P1/P2 条目待办 |
| 体验层 | 流式、Swipe、检查点、GM 审批、调试面板 | 有调试快照/追踪；无用户侧 Swipe/回滚/审批流 |

## 三、整合演进路线

### Phase A：先夯实“故事成立 + 确定性 + 叙事稳定”

#### A1 内容与体验遗留（来自 12-14 计划）

- 核心机制结论补第二条独立来源（现以某物证来源线索为主）；
- 落地表格式 SAN 触发点（哪一拍、什么行为、哪种 SAN 检定）；
- 终局时机信息前置（`knows_bell_timing` 的可达性与叙事翻译）；
- 明确每节点拍数上限与 30/45/60 分钟压缩预案；仪式时钟按节点/拍数推进；
- 限暗线私聊频率并提前说明默认结算；
- 终局选择叙事翻译（钟声前/后落笔、割绳、阻止落笔）；
- 单人暗线厚度、AI 断言、盲评补充。

#### A2 确定性约束扩展（延续 2026-12-15 经验）

- 保持原则：**硬约束来自实时状态与工具检查，不写“永远不能……”的限制性叙事**；
- 把实时资产检查扩展到更多工具：技能/属性/道具/出口/flag/物品 id；
- 需要道具或属性时，故事 Agent 只从实际角色卡、背包、`party_inventory`、`npcs[].items` 中选择；
- 可引入回合级结构化提交/闭集事件词汇校验（`submit_turn` 思路），校验失败给出可恢复代价而不是半截状态；
- 为关键确定性约束补正反测试和真实模型输入回归。

#### A3 叙事引导基础（NG-1 ~ NG-4）

- **NG-1 口音/视角锚点**：每个角色/NPC 2–3 句样本原句 + 口吻特征，按在场者注入；
- **NG-2 回合场景关键帧**：地点/时间/在场者目标/当前节点拍数/已确认事实/禁止提前揭示/允许线索路径/篇幅/结尾问句，靠近 prompt 末尾；
- **NG-3 显式三本账**：事实台账（来源/是否公开/`known_by`）、计划/伏笔、角色已知矩阵；注入当前场景相关切片；
- **NG-4 伏笔/开放线索台账**：由线索→结论、节点链接、hook_events、remaining_beats 派生 open/resolved/missed，回合后检查提前回收/遗漏。

### Phase B：补架构短板（延迟、记忆/RAG、调度、审查）

#### B1 延迟与流式（LAT）

- 主对局叙事改为 SSE/WebSocket 逐句/分块推送，先出首段；
- 制定延迟预算并埋点：意图/路由 <150ms、规则 <10ms、首 token 300–600ms、可见首段 <2–3s、完整生成 5–10s；
- 规则可判定的意图先走规则；摘要保持确定性规则压缩，不额外调 LLM；
- 分级模型路由预留（常规/关键/终局）；开局/准备阶段预生成重度内容；测试预生成候选方案；
- 控制单回合 LLM 调用次数与工具调用次数。

#### B2 记忆与 RAG 升级（MEM）

- 固化四层预算装配：工作记忆 / 结构化状态块 / 滚动摘要 / 冷档案检索，状态永不进摘要；
- 检索按类型分段（地点事件/ NPC/线索证词/谜题），避免串类召回；
- 保留 BM25 基线，补最小向量接口/可选小 embedding，仅在实测有增益时启用；
- 知识三账：不可变设定 / 追加正典 / 每角色已知（目击/听闻/推断），与 `secret_line`、NPC trust、线索来源组对齐；
- 增加记忆/RAG 回归测试：跨轮指代、陈旧线索不抢答、秘密不检索泄露。

#### B3 多人调度（SCHED）

- 回合队列与输入防抖（约 500ms），同房间串行执行，明确“上一条处理中”反馈；
- Director/发言权：明确谁在行动、谁在等待，NPC/GM 只调工具，玩家不能替其他玩家宣告行动；
- IC/OOC 分离与私密频道隔离：OOC/偏好不写入世界事实；
- 与现有 WebSocket 事件、solo/scene、暗线线程、行动锁整合。

#### B4 生成后审查与修订（NG-5）

- 在 `NarrationGuard` + `NarrationValidator` 基础上，按需启用 `SemanticReviewService`；
- 只查：状态/数值矛盾、知识边界/秘密泄露、run sheet 外关键事实、缺失失败代价；
- 仅在硬校验失败、高风险节点、终局、暗线场景触发一次轻量修订；
- 修订不改已落库工具结果，记录审查问题到 turn_snapshot。

### Phase C：体验与扩展（有资源再做）

- **EXP-1 Swipe/重生成与检查点**：正文 variant 绑定状态版本，不覆盖旧版本；按幕/节点检查点；调试面板展示注入上下文/工具/状态变化；
- **EXP-2 GM 审批**：人类 GM 模式提供短时审阅/改写/否决生成建议；
- **NG-6 关键词世界书**：预设模组地点/NPC/物品/旧案条目按关键词/可见性触发，预算内注入；
- **NG-7 生成式故事场景卡**：`narrative_direction` / `scene_setting` / `key_points` / `tone` / `character_state_keyframe`；
- **NG-8 去 AI 味文风配置**：内容包 `style_guide` 轻量约束；
- **NG-9 视角关键帧/第一人称中间稿**：仅暗线/私聊/高压/结局可选；
- 语音/TTS 链路（如做，端到端目标 <1.2s，硬上限 2s）。

## 四、原则与不做的事

- 不做纯 LLM 文字冒险；状态、骰子、规则、物品归属永远由引擎裁决；
- 不用“永远不能”“强行合理”等限制性叙事代替确定性检查；
- 不把完整 8 环节长篇创作状态机搬进实时回合，只用于准备/生成阶段；
- 不把可变数值放进摘要；检索历史不是权威事实；
- 不让模型自判骰点、自增属性或发明不存在的技能/道具；
- 不为了审查每回合额外多调大模型；成本/延迟可控才启用；
- 不用 mock 代替真实模型验收；验收记录必须包含模型、场景、关键输出。

## 五、验收标准

1. 每个确定性改动有单测正反例；
2. 每个叙事改动跑真实模型 `deepseek-flash`，逐回合阅读公开叙事与私密消息；
3. 延迟优化有首 token/首段/完整回合耗时埋点与对比数据；
4. 记忆/RAG 改动有召回正确率、串类/泄密/陈旧线索测试；
5. 多人调度改动验证并发行动、回合排队、可见性隔离；
6. 演进项按 Phase A → B → C 推进，未完成项不伪装为已完成。

## 五（附）、2026-12-15 实施进度

已完成：

- Phase A1：某奖励线索补证词第二来源（覆盖仪式机制与关键时机判定）；表格式 `san_triggers` 注入当前节点；终局 `choice_narrative` 叙事翻译；`pacing.beat_world_minutes` 按节点/拍推进世界时钟与压缩预案；暗线每节点最多 1 次且首条私聊提示默认结算。
- Phase A2：实时物品/线索/属性约束（`party_inventory`、`npcs[].items`、`requires_item`、属性/技能来自角色卡与工具校验）。
- Phase A3 / NG-1~4：角色与 NPC `voice` 锚点注入；每回合 `scene_keyframe` 放在系统提示末尾；显式 `knowledge_ledger`（已知矩阵/边界）与 `foreshadowing_ledger`（开放线索/结论/钩子/剩余节点）；`style_guide`。
- Phase B1（部分）：主对局 `POST /rooms/{id}/actions/stream` SSE 逐字推送 narration，前端流式预览与回退；流式 JSON 解析失败/网络异常自动回退普通响应链；阶段延迟埋点 `phase_timings_ms`（含流式 `first_token_ms`）；模型分级配置 `llm_plan_model` / `llm_narrate_model` / `llm_ending_model`（空值回退主模型）。真实模型实测：角色对关键物品归属的断言与实时状态一致；模型偶发忽略 JSON 约束时回退普通响应，仍能产出正常叙事。
- Phase B2：检索类别（npc/clue/system/narrative）与每类配额、线索事件纳入检索；四层记忆预算元数据；新增本地 bigram 哈希向量检索 `LocalHashingVectorRetriever`，默认关闭、`retrieval_vector_enabled` 开启时作为 BM25 补充召回并受 scope 过滤；新增跨局冷档案：房间结束时为每个参与者写入 `SessionArchive`（确定性摘要/角色快照/run sheet 摘要），新房间同档案/同内容包上下文注入 `world.cold_archive` 检索结果。
- Phase B3：开局初始化 `turn_order` / `turn_member_id` / `turn_member_name`，主场景按座位严格轮转并拒绝越权行动（`NOT_YOUR_TURN`），每次主线行动后推进；单独行动不受主线顺序限制；前端行动防抖（300ms）+ 等待队列；服务端并发锁、讨论区 OOC 仅写入 `room.chat`（`ooc=true`，不进 GM 上下文）、可见性与暗线隔离沿用。
- Phase B4 / NG-5：叙事校验失败时单次修订闭环 + 修订元数据；规则/语义复核后仍失败才回退；叙事后果审计与候选行动并行生成，缩短回合尾部延迟；候选预热缓存（`ActionOptionAgent.prefetch` 在叙事返回后立即后台预热 action_options，按叙事文本缓存并支持 TTL/容量上限；`generate` 命中缓存不重复调用模型；mock/关闭开关时跳过）。
- Phase C：NG-6 关键词世界书（含线索门槛）；NG-7 生成式故事节点 `scene_card`；NG-8 `style_guide` 文风约束；NG-9 可选第一人称视角中间稿（`narration_perspective_intermediate_enabled`，仅单独行动/高压/结局可触发，默认关闭，渲染为 `perspective_keyframe` 约束最终叙事）；房间检查点 `POST/GET /rooms/{id}/checkpoints` 与 `POST /rooms/{id}/checkpoints/{checkpoint_id}/restore`（快照包含状态/run sheet/场景/角色/道具，仅房主可创建与恢复）。
- Phase C 追加：人类 GM 每回合审批流（房间设置 `gm_approval_enabled`，玩家行动挂起为待审批，`GET /rooms/{id}/gm-approvals`、`POST .../approve`、`POST .../reject`，审批通过可改写行动文本后按原玩家执行；GM 辅助面板内增加待审批行动列表、改写文本框、批准/驳回按钮）；正文 Swipe（`POST /rooms/{id}/narrations/swipe`，保持状态/工具结果不变生成同回合 variant，写入 `narrative.completed.payload.variants` 并绑定 `turn_id`/状态版本，前端最近一条叙事显示“换一种写法”按钮）；四名预设角色补充 `solo_hook`（单人触发点 + 私人线索）改善单人暗线厚度；增加 OpenAI 兼容 embeddings 适配器 `OpenAIEmbeddingVectorRetriever`（配置 `embedding_api_url`/`embedding_model`/`embedding_api_key` 后启用，失败回退本地哈希向量）。

尚未落地（后续继续）：

- 盲评人工评分补齐与完整真实模型多轮长局验收记录；
- 真实 embedding 服务实测（本地哈希向量已提供接口、开关与测试）；
- 候选预热缓存（当前已将后果审计与候选行动并行生成，首 token/阶段耗时已埋点）。

## 六、与旧计划的关系

- `2026-12-14_followup_evolution_plan.md`：内容、节奏、暗线、盲评具体问题的来源；其未完成项并入 Phase A/C；
- `2026-12-15_narrative_guidance_evolution_plan.md`：NG-1 ~ NG-9 的细节来源；并入 Phase A/B/C；
- `2026-12-15_deterministic_constraints_experience.md`：确定性约束原则与测试方法，作为 A2 与后续所有工具改造的硬约束；
- 本文件作为 2026-12-15 之后的**总演进计划**，后续新需求先归入对应 Phase/条目。
