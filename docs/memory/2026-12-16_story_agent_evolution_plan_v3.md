# 故事 Agent 调试与演进计划 v3（2026-12-16）

> 状态：计划文档，先固化路线，不改写既有已完成能力。  
> 基线：`docs/memory/2026-12-15_platform_baseline_evolution_plan_v2.md`、基准故事内部经验与量化记录（见黄金集 manifest `golden_story`）。  
> 脱敏约定：迁移计划只使用角色/阶段/机制等抽象称呼；具体故事名、人物名、地名、道具名与剧情描述仅保留在内部黄金集与调试记录中，不在本计划复述。  
> 定位：v2 的增量演进版。把用户给出的六条生成/长篇写作参考，与基准预设故事实战经验（已脱敏）、分层量化评测合并为一条可执行路线；不重复 v2 已落地项，不把“长篇写作状态机”硬塞进实时跑团回合。
> **当前阶段验收与调试原则（2026-12-16 追加）**：所有验收和测试都必须使用**新房间**，禁止复用重复房间/历史房间；当前重点是调试**新房间生成故事质量**，以及 **Agent 参与能不能讲好这个故事（合理、不跳戏、有沉浸感）**。不得用旧房间结果、接口成功、节点推进或结局出现代替新房间的新生成故事逐回合阅读验收。  
> **验收对象进一步明确（2026-12-16 追加）**：调试对象是 **Agent 自身的通用能力**，不是某一个故事、某一套设定或某一局游戏的表现；单个故事/单局只能是测试用例，不是优化目标。详见第十二节。

## 一、输入依据

### 1.1 用户给出的六条参考

1. **分层拆解、分治生成**：按 立意 → 世界观/角色 → 全书大纲 → 卷/章纲 → 场景卡 → 正文 分阶段生成，上一阶段输出强制作为下一阶段输入。
2. **人管整体、模型管细节**：单次稳定输出约 400–700 字，场景描述越具体，情节走向越可控。
3. **用中间产物做唯一事实来源（SSOT）**：把提纲、人物设计、场景计划持久化，解决长文里上下文丢失和幻觉。
4. **叙事关键帧（Narrative Keyframing, UIST 2025）**：把情节、角色状态、视角做成“关键帧”，配合“不许覆写、情绪外化为动作、严格字数”等约束；“不许新增重大情节”暂不启用，见第三节。
5. **把叙事理论直接变成控制信号**：故事弧型、转折点、冲突元组、Propp 功能序列、伏笔显式埋设与回收等。
6. **长篇一致性工程**：8 环节状态机 + 四本台账（人物、事实、世界观、伏笔）+ 按需检索注入，区分“已发生事实 / 未落实计划 / 角色当前已知”。

### 1.2 基准预设故事经验与量化基线（已脱敏）

来自基准故事内部经验量化记录（迁移引用时仅保留抽象机制，不复述具体名称/描述）：

- **硬约束来自实时状态与工具校验**，不是“永远不能”叙事禁令；LLM 只消费确定性结果。
- **线索来源、物品归属、知识边界、结局条件、时钟单调、无效回合回滚**必须可审计。
- **验收必须逐回合读 GM 真实回复**；真实模型 `deepseek-flash` 为准，不以 mock 或接口 200 代替。
- **故事质量不可完全量化**：分层观测，硬指标做门槛，软指标做排序，保留原始分项与人工偏好；当前偏好基线对局（内部代号不在此复述）。
- 已暴露的量化缺口：某可选分支节点三局均未解决、线索发现率 5/12、VAD 词典覆盖仅 22%–52%、无分项人工评分/评审一致性、无真实读者行为数据、黄金集为历史版本且落后于当前单检定/单 AI 门槛。

## 二、当前平台能力与差距（按六条参考逐项对照）

| 参考 | 当前已有 | 主要差距 |
| --- | --- | --- |
| 1. 分层拆解 | `StoryGeneratorService.generate_draft` 生成梗概/候选节拍；`generate` 生成节点图、线索、结局、场景卡；`StoryPrepService.brief/chat` 支持方向确认；预设模组由 JSON 手工分层 | 阶段链未串成可恢复流水线；缺少世界观/角色/卷章纲等中间层产物；生成器一次性产出完整节点图，失败或缺项难定位；生成式故事与预设模组未共用同一中间产物协议 |
| 2. 人管整体、模型管细节 | 人类 GM 每回合行动审批/改写；正文 Swipe 变体；`story_brief`/notes；场景压力字数分档（高100/常规180/低280字） | 缺少阶段级（立意/世界/大纲/场景卡）审批、diff 与锁定；400–700 字只适合准备/长文草稿，尚需与实时回合短字数分档明确区分；人改上游后下游未自动失效/重算 |
| 3. 中间产物 SSOT | `run_sheet_json` 为模组 SSOT；`state_json` 为运行状态；事件流、`turn_snapshot`、房间检查点、`SessionArchive` 冷档案 | 缺少统一 `StoryBlueprint`（阶段化提纲/人物/场景计划）与版本/来源/状态；`story_brief` 仅存于 state 且结构零散；缺少“蓝图→run_sheet 投影”的单向派生与漂移检查 |
| 4. 叙事关键帧 | `ContextService._scene_keyframe` 每回合生成地点/目标/拍数/必需事实/禁止揭示/压力/口吻/收尾规则并注入 prompt 末尾；`perspective_keyframe`；生成式场景卡含 `character_state_keyframe`；`NarrationGuard`/`NarrationValidator`/`cap_narration` | 关键帧未持久化进回合快照/检查点，无法回放与对比；关键帧约束未统一为可校验 schema；“不许覆写/情绪外化为动作/严格字数”没有确定性或分级审查闭环；plan 与 narrate 之间共享同一关键帧对象尚未显式化 |
| 5. 叙事理论控制信号 | 节点图/`beats_required`/`pacing`/`world_events`/`hook_events`/`guidance`；`foreshadowing_ledger` 提供开放线索/结论/钩子/剩余节点；评测侧已有 VAD、张力探针、风格/世界回应报告 | 无显式故事弧型/转折点目标位置/冲突元组/Propp 功能序列 schema；伏笔只有派生列表，缺少“埋设→强化→回收/过期”生命周期与回收审计；信号未成为 plan/narrate 的控制输入，也未进入诊断与量化报告 |
| 6. 长篇一致性工程 | 已有 `knowledge_ledger`（public_facts/character_known/boundaries）与 `foreshadowing_ledger` 的派生版本；`ContextService` 分层装配 world/story_bible/state/character/party/scene/messages/retrieval/memory/required_facts；RAG/冷档案与策略注入；`NarrationGuard`/`NarrationValidator`/可选 `SemanticReviewService` | 尚未形成显式四本台账（人物/事实/世界观/伏笔）及版本；事实与“未落实计划”“角色当前已知”只在 `public_facts` 与 prompt 规则中近似区分；台账回写与事件同事务、检索按台账可见性过滤、矛盾/伏笔审计未闭环；8 环节长篇状态机尚不存在（且不应进入实时回合） |

## 三、设计边界（先写死，避免走偏）

1. **长文工程只进准备/生成阶段**：8 环节状态机、卷章纲、Propp 序列、400–700 字正文草稿，用于“生成故事/准备故事”，不进入实时 TRPG 回合循环。
2. **实时回合保持轻量**：继续以 `state + tools + 事件流 + turn_snapshot` 为核心；长度继续按 `scene_pressure` 分档，不把 400–700 字强加给每一回合。
3. **允许创造新情节与玩家事实，但必须走工具落库**：当前只保留“不许覆写已确认事实/状态”的约束；**暂不启用“不许新增重大情节”**——这个度很难把握，容易限制想象力，先允许在游戏进程与生成阶段继续生成新情节，由工具/台账记录来源与状态；后续若确需启用，应做成可配置软约束并先做人工评测。
4. **硬门槛只判可判定的**：状态/数值/可见性/引用完整性/时钟/字数/秘密泄露用确定性检查；气氛、情绪外化、文风、弧型契合度用 LLM/人工软评审，不阻断发布，不改写已落库状态。
5. **数据驱动**：弧型、转折点位置、冲突字段、功能序列词表、字数区间、禁用词等来自配置/内容包/蓝图，不把具体故事名、人物名或固定剧情词写进流程。
6. **不锁结局、不 railroad**：叙事理论信号是引导/诊断，不是硬锁；实时跑团中玩家偏离弧型时记录偏差、允许恢复或重规划。
7. **不编造评测数据**：读者行为未上线前标记不适用；人工评分/一致性/LLM 校准缺失时如实记录，评分必须保留原始分项。

## 四、演进路线

### Phase A：评测基线先行（先量，再改；1–2 天）

目标：让后续每项规则变化都能被量化与回归，不凭感觉验收。

- **A-1 量化脚本纳入常态检查**
  - 已新增 `scripts/story_quant_metrics.py` 与量化报告（路径见黄金集 manifest `golden_story.quant_report`）；补 `tests/test_story_quant_metrics.py` 保证确定性指标不漂移、输出 schema 稳定。
  - 把 `story_quant.v1` 的文本/结构/人物指标接入 `scripts/story_eval.py --quant` 或独立报告；文档中固定“原始分项 JSON”而非单一总分。
- **A-2 新真实模型黄金集与基线**
  - 用当前代码（单公开检定、单 AI 消息、失败前进分级、线索来源校验）新跑基准预设故事真实模型整局并导出黄金集，不改写三局历史黄金集文件。
  - 补测某可选场景分支、至少一条暗线决定、个人道具公开、四类终局中的至少两条；记录模型、场景、逐回合 GM 原文与量化报告。
- **A-3 扩充情绪词典与诊断**
  - 扩充 `app/content/eval/vad_zh.json` 中文词表（或支持可配置完整 NRC-VAD 中文映射），目标句子覆盖率 ≥ 60%；仍只作为诊断，不做发布门槛。
- **A-4 人工盲评补齐**
  - 导出偏好基线对局 vs 最新版本盲评对（目标 20–30 对），至少 2 名评审；收集分项评分 + 相对胜者，计算 Cohen's kappa / Krippendorff's alpha / ICC 与 Spearman/Kendall 校准；未达阈值前只看相对偏好，不上线自动评分。
- **验收**：新黄金集可回放；`story_quant` 脚本与测试通过；量化报告保留 raw metrics；不修改历史黄金集与共享 MySQL 历史事件。

### Phase B：叙事关键帧与四本台账（实时体验与一致性优先）

目标：先把现有实时回合的“关键帧 + 台账”做硬，直接对应参考 4、6 的可落地部分。

#### B-1 Narrative Keyframe 统一 Schema 与持久化

- 新增领域模块 `app/domain/narrative_keyframe.py`（或在现有 `ContextService._scene_keyframe` 基础上抽取），统一字段：
  - 情节：场景/节点、当前拍/总拍、本拍目标、允许发现的线索/路径、必需事实、禁止揭示、允许玩家新增事实（TRPG=true / 静态正文=false）；
  - 角色：在场角色/NPC、当前已知事实切片、物品/位置/状态、目标与关系、情绪外化为动作的约束；
  - 视角：公开/私密/单人/暗线、视野边界、代词规则（公开“你们”，密语“你”）；
  - 约束：字数区间/压力档、`no_overwrite`、`style_guide`、收尾规则；允许生成新情节（不设“不许新增重大情节”限制，新情节须记录来源并落台账）；
  - 来源：由哪些事件/状态/节点派生、版本号、生成时间。
- 每回合把关键帧写入 `turn_snapshot`（含 `keyframe_version`）与检查点；调试面板/诊断可对比“关键帧意图 vs 实际叙事”。
- `plan` 阶段读取同一关键帧作为工具/检定边界；`narrate` 阶段在系统提示末尾注入同一关键帧；`perspective_keyframe` 作为其子视图。

#### B-2 关键帧校验与一次修订闭环

- 确定性校验：
  - 长度：实时回合沿用 `scene_pressure` 上限（cap 只在句子边界截断或标记超限）；静态长文草稿按蓝图 `word_range`（如 400–700 字）校验并记录偏差；
  - 禁止揭示：复用 `NarrationGuard`/`NarrationValidator` + 现有 `forbidden_reveals`；
  - 覆写/越权：检查叙事是否改写已确认状态/物品归属/角色已知边界；**不设“不许新增重大情节”限制**，新出现的人物/场景/情节只记录来源与变更，允许进入后续蓝图/台账，供人工观察；
  - 事件落库：叙事提到的持久世界变化必须有对应工具/事件，否则告警。
- 软校验（可选、按风险触发一次修订）：情绪是否外化为动作/感官、是否解释腔、文风是否符合 `style_guide`；记录 issue 码但默认不阻断。
- 校验结果（`keyframe.violation`、`keyframe.revision`）写入快照/诊断，不改变已落库状态；保留现有单次修订闭环与延迟预算。

#### B-3 四本台账 v1（人物 / 事实 / 世界观 / 伏笔）

- 新增 `app/domain/story_ledgers.py`，将现有 `knowledge_ledger` 与 `foreshadowing_ledger` 升级/映射为四本账：
  1. **人物台账**：角色/NPC 身份、公开属性、状态/条件、物品与位置、目标/关系/口吻、秘密与知识边界、视角归属；
  2. **事实台账**：`fact_id`、文本、来源（事件/线索/节点/工具）、状态 `confirmed / planned / retracted`、可见性（公开/私密/玩家/角色已知）、`known_by`、证据来源；
  3. **世界观台账**：地点/区域、时间线/世界规则、世界事件、NPC 位置与状态、不可变设定；支持关键词检索注入但以状态权威；
  4. **伏笔台账**：`setup_id`、埋设来源、可回收节点/条件、当前状态 `planned / planted / reinforced / paid_off / expired / missed`、可见性、关联线索/结论/钩子。
- 兼容策略：预设模组与运行中房间由现有 `run_sheet_json` + `state_json` + 事件流**确定性投影**出四本账；不要求立刻迁移全部数据；旧字段保持只读兼容，新增字段可选。
- 写入规则：状态变更仍由工具/规则在事务内落库，同时写 ledger 事件（如 `ledger.fact.confirmed`、`ledger.foreshadowing.paid_off`、`ledger.character.updated`）；每个事实必须有来源；计划（planned）不得被当作已发生事实注入叙事。
- 注入规则：上下文只注入当前行动者/场景/可见性相关的切片；按预算裁剪；检索结果按台账状态与 `known_by` 过滤；角色已知矩阵继续严格隔离暗线/秘密。

#### B-4 一致性与伏笔审计

- 回合前/后检查：
  - 不得把 `planned` 当 `confirmed`；
  - 不得让角色知道超出其 `known_by` 的事实；
  - 不得与已确认事实/世界规则/物品归属矛盾；
  - 关键伏笔长期未回收、未埋设即回收、或提前回收时产生诊断告警（`foreshadowing.overdue/premature/orphan`）；
  - 保持“不锁结局”原则：伏笔过期只提示，不强行改写结局，除非蓝图/模组显式声明。
- 诊断面板新增台账摘要、矛盾/过期告警；玩家可见文档仍与调试附注分离。

#### B-5 验收

- 单测：关键帧 schema/持久化/字数与禁止揭示/覆写检查；四本账投影与旧数据兼容；事实/计划/角色已知隔离；物品归属与暗线私密边界；检查点恢复含 keyframe/ledger 版本。
- 真实模型（`deepseek-flash`）：基准预设故事整局 + 至少 1 个生成式故事，逐回合读 GM 原文，确认无提前泄密、无计划当事实、无关键帧丢失；量化报告显示必需事实召回/世界回应率不退化。
- 旧能力不退化：三局历史黄金集仍可加载，历史事件流不改写；现有全量测试通过、分层检查 PASS。

### Phase C：分层生成、SSOT 与人类阶段审批（对应参考 1、2、3）

目标：让生成式故事从“一次拼装节点图”升级为可恢复、可审查、可追溯的分层产物流水线。

#### C-1 StoryBlueprint v1（SSOT）

- 新增领域模型 `app/domain/story_blueprint.py`（或等价 schema），包含阶段产物：
  - `theme`（立意/主题/基调/内容分级）
  - `world`（世界观/规则/地点/时间线）
  - `characters`（玩家角色需求 + NPC 目标/态度/知识/秘密/口吻/关系）
  - `outline`（幕/卷/章节或关键情节节拍、结局方向、弧型信号）
  - `scene_cards`（每个场景卡：目标、冲突、关键事实、线索来源、可选行动、字数区间、关键帧模板）
  - `prose`（可选长文草稿/最终稿；运行中故事可无）
- 每个产物带：`id`、`schema_version`、`status`（draft/reviewing/approved/locked）、`source`（人/模型/模组导入）、`version`、父阶段引用、内容 hash。
- 持久化：蓝图作为 `run_sheet_json["blueprint"]`（或独立表，需迁移则用 Alembic）与版本快照，检查点包含；`run_sheet` 只作为蓝图到实时规则引擎的**单向投影**，不允许运行时偷偷改蓝图。
- 预设模组提供 `blueprint` 投影（只读），生成式故事先产出 blueprint 再投影为 `run_sheet`；两者复用同一套校验。

#### C-2 分层生成流水线

- 将 `StoryGeneratorService` / `StoryPrepService` 拆成显式阶段函数（每阶段输入 = 已批准的上游产物 + 玩家冒险设想/标签/角色钩子）：
  `theme → world/characters → outline → act/chapter beats → scene_cards → prose(可选)`。
- 每个阶段：
  - 输出 JSON schema 校验；
  - 上一阶段输出强制注入下一阶段 prompt；
  - 失败或校验不通过只重试本阶段，不污染已批准上游；
  - 记录阶段耗时、模型、token、重试次数到事件/调试快照。
- 生成式故事运行仍可只用 `outline + scene_cards` 投影出节点图；长文模式才继续生成 `prose`。
- 模型输出字数按参考 2：**长文场景正文目标 400–700 字**（配置可调），实时回合仍用 `scene_pressure` 上限。

#### C-3 人类整体掌控与阶段审批

- 复用人类 GM 机制，增加阶段级审批接口/面板（仅房主 GM）：
  - 查看阶段产物、编辑、批准、驳回并填写修改意见；
  - 批准后锁定该版本；修改上游阶段时自动标记下游 `stale`，需重新生成/确认；
  - 生成/发布前展示蓝图摘要与差异（人名、场景、结局方向、关键线索来源）。
- 不把完整 8 环节强塞实时回合；运行期 GM 仍用现有行动审批、改写、Swipe。

#### C-4 蓝图一致性与阶段门禁

- 确定性检查：节点图可达/无环/结局 guaranteed/线索引用/场景卡引用/人物引用/伏笔可回收；所有 `run_sheet` 引用必须来自蓝图已批准版本；禁止蓝图与投影漂移；生成式故事结局兜底可解析。
- 测试：阶段顺序与幂等；上游变更使下游失效；批准锁定；投影等价旧 `run_sheet` 行为；失败重试不覆盖已批准阶段。

#### C-5 验收

- 生成一个短篇生成式故事完整走通分层链与至少一次人工修改→下游重生成；
- 蓝图/检查点可恢复；旧预设模组无需改造即通过投影读取；
- 真实模型生成后逐回合/逐场景验收：无越权设定、关键事实兑现、字数区间与风格达标；
- 不改变现有基准预设模组行为与黄金集事件流。

### Phase D：叙事理论控制信号与长篇 8 环节状态机（对应参考 5、6 的高级部分）

目标：在 Phase B/C 的 keyframe 与 blueprint 之上加入可控叙事理论与长篇一致性流程；保持实时回合不 railroad。

#### D-1 Narrative Signals Schema（数据驱动）

- 在蓝图/模组中增加可选 `narrative_signals`：
  - `story_arc`：弧型 id + 参数（如稳步上升/先升后降/过山车等），词表与映射放内容包配置；
  - `turning_points`：目标位置（如 25%/50%/75% 或 `beat_index`）、角色（转折/发现/逆转）、条件；
  - `conflict`：主角目标、阻力/对手、赌注、升级/复杂化、可能的解决方向；
  - `plot_functions`（可选）：可配置的 Propp 功能序列子集或自定义叙事功能序列，仅用于生成/诊断；
  - `foreshadowing`：显式埋设点、强化点、回收条件、过期条件、可见性（与四本账共用 schema）。
- 所有具体词表/数值从内容包或配置读取；代码不写死具体故事名称或固定情节词。预设模组可逐步补齐；缺失时平滑降级为隐式弧线。

#### D-2 控制信号注入与偏差处理

- 上下文注入当前阶段：当前弧段、下一转折点目标、当前冲突元组、开放伏笔；与关键帧合并放在系统提示末尾硬约束区。
- 实时跑团中：
  - 玩家行动优先；若偏离弧型/转折点，记录 `arc.deviation` 与原因，不强行驳回；
  - 通过已有 recovery/replan 机制或 NPC/世界事件自然拉回；不硬锁结局。
- 生成/长篇草稿中：校验转折点位置偏差、场景长度方差、冲突明确性、伏笔回收率；不达标自动进入一次修订或标记警告。

#### D-3 伏笔生命周期与审计扩展

- 四本账中的伏笔台账增加生命周期事件与审计：
  - 埋设（setup）→ 强化（reinforce）→ 回收（payoff）→ 过期（expired）/遗漏（missed）；
  - 检查：提前回收、无埋设回收、长期未回收、同一伏笔重复投喂；
  - 诊断报告与量化脚本输出 `foreshadowing_payoff_rate`、`premature_payoff_count`、`overdue_open_count`。
- 保持“红线”原则：核心线索必须可获取，奖励伏笔可缺失；不因台账硬锁玩家选择。

#### D-4 长篇 8 环节状态机（仅准备/生成阶段）

- 8 环节：`立意 → 世界观 → 人物/角色 → 全书大纲 → 卷/章纲 → 场景卡 → 正文草稿 → 审查定稿`。
- 状态机能力：阶段状态持久化、可中断恢复、阶段重跑、上游变更失效下游、检查点、人工审批记录、失败只回滚本阶段；与 Phase C 的蓝图字段统一。
- **边界**：实时房间不使用该状态机；实时回合依赖 Phase B 的轻量关键帧 + 四本账。

#### D-5 验收

- schema 校验：弧型/转折点/冲突/伏笔引用与蓝图一致；
- 单测：伏笔生命周期、提前/遗漏告警、弧型偏差不锁结局、8 环节恢复与失效；
- 真实模型验收：基准预设故事（投影信号）不退化；一个生成式故事完成分层生成+长篇状态机+审查；逐回合/逐场景确认叙事理论信号未导致抢话、跳关或泄密；
- 量化：报告输出转折点位置偏差、伏笔回收率、弧型拟合（VAD/张力，仅诊断）。

### Phase E：调试、硬门槛与持续回归（贯穿 A–D）

- **硬门槛（CI / 发布前）**：
  - `story_eval` 结构 gates + 新增蓝图/关键帧/台账 gates：图可达、结局覆盖、必需事实召回、泄露边界、单公开检定/单 AI 消息、无可见工具错误、时钟单调、线索来源匹配、物品归属、角色知识边界、关键帧约束、台账引用完整；
  - 任何硬门槛失败不得以“总分”掩盖；保留逐项 raw 结果。
- **软指标与排序**：
  - 人工盲评相对偏好 + 分项维度（1–5/1–10）+ Elo/Bradley–Terry（达到样本量后）；
  - 评审一致性（kappa/alpha/ICC）；LLM Judge 仅做相对排序，必须通过人工子集校准；
  - 自动指标只作诊断与解释，不做单一“故事分”。
- **调试观测**：
  - `debug_snapshot` / `diagnosis_service` 增加：keyframe 快照与违规、四本账摘要与矛盾、蓝图阶段/版本、弧型/转折点偏差、伏笔生命周期；
  - 自动告警：`turn.invalid`、`clock.jump/non_monotonic/discontinuity/missing`、`clue.source_mismatch`、`keyframe.violation`、`ledger.contradiction`、`foreshadowing.*`、`blueprint.stale`；
  - 玩家可见记录与调试附注继续物理分离。
- **真实模型测试矩阵**：
  - 预设基准故事回归（多条结局/线索来源/暗线/个人道具/关键物品归属/时钟/SAN 回退）；
  - 生成式故事短篇与长篇各至少 1 条；
  - 四类测试输入：主线推进、想象/非常规行动、恶意破墙、拒绝/沉默；每次记录模型、场景、关键逐回合输出与问题。
- **验收标准**：不退化旧黄金集加载；全量测试通过；分层检查 PASS；JS 语法检查通过；验收文档注明模型与场景，不用 mock 代替真实模型。

## 五、推进顺序与依赖

1. **Phase A（先做）**：新真实模型黄金集 + 量化脚本测试 + VAD 扩充 + 盲评补齐。依赖：无。
2. **Phase B（下一步）**：关键帧统一/持久化/校验 + 四本账 v1 + 一致性审计。依赖：A 的基线可对比。
3. **Phase C**：StoryBlueprint SSOT + 分层生成流水线 + 阶段审批/门禁。依赖：B 的台账与关键帧 schema 稳定；C 产出的场景卡/伏笔直接供 B 使用。
4. **Phase D**：叙事理论信号 + 伏笔生命周期 + 8 环节长篇状态机。依赖：C 的蓝图与 B 的台账。
5. **Phase E**：贯穿每个阶段；每个 Phase 结束后跑一次真实模型与量化回归，不把未完成项伪装已完成。

**分期优先级**：A → B → C → D；若资源有限，优先 A + B（直接改善当前实时跑团结体验与一致性），再做 C（生成式故事质量），D 的 Propp/弧型高级分析可渐进落地。

## 六、明确不做（与 v2 保持一致）

- 不把完整 8 环节长篇状态机、卷章大纲、Propp 全序列搬进实时 TRPG 回合；
- 不把 400–700 字强加给实时回合，实时长度继续服从 `scene_pressure` 分档；
- 不用硬拒绝/永久禁令替代状态与工具校验；不因弧型/伏笔台账锁死玩家结局；
- 不做单一“故事总分”或 LLM 绝对分硬门槛；BLEU/ROUGE 不作为故事质量门槛；
- 不以 mock、接口 200、节点推进、结局出现代替真实模型逐回合阅读验收；
- 不修改历史黄金集事件流；不删除共享 MySQL 历史审计行（只标注历史版本）；
- 不把具体故事/人物/剧情硬编码进流程；规则词表从内容包/配置/蓝图读取。

## 七、代码与文档落点（实施时参考）

- 领域模型：`app/domain/story_blueprint.py`、`app/domain/narrative_keyframe.py`、`app/domain/story_ledgers.py`、`app/domain/narrative_signals.py`（新）；
- 生成与准备：`app/application/story_generator_service.py`、`story_prep_service.py`；
- 上下文与叙事：`app/application/context_service.py`、`game_service.py`、`narration_guard.py`、`narration_validator.py`、`semantic_review_service.py`、`openai_compat.py`；
- 调试与评测：`app/application/debug_snapshot.py`、`diagnosis_service.py`、`story_eval_service.py`、`scripts/story_eval.py`、`scripts/story_quant_metrics.py`；
- 内容/数据：内容包 `schemas/run_sheet.schema.json`（可选扩展）、模块 JSON 的 `narrative_signals`/`blueprint` 投影、`app/content/eval/vad_zh.json`；
- 测试：新增 `tests/test_story_blueprint.py`、`test_narrative_keyframe.py`、`test_story_ledgers.py`、`test_story_quant_metrics.py`，并扩展基准故事专项测试、规则/线索/道具/演进回归测试；
- 文档：更新 `docs/spec/44_story_quality_evaluation.md`、本计划、脱敏后的经验迁移记录与每轮真实验收记录（玩家可见/调试附注分离）。

## 八、与 v2 计划的关系

- 本文承接 `2026-12-15_platform_baseline_evolution_plan_v2.md` 的 Phase A/B/C，不推翻已完成项；新增的是**关键帧持久化/校验、四本账完整化、蓝图分层生成、叙事理论控制信号、8 环节长篇状态机边界内落地、持续量化回归**。
- 基准预设故事作为“预设故事 + 真实模型验收样本”继续作为回归基线；生成的普通故事必须复用同一套状态机/工具/台账/关键帧/评测协议，不另起分支，也不复制基准故事的具体词和剧情。本计划中的迁移经验已做脱敏：具体故事/人物/描述只保留在内部黄金集与调试记录中，不进入通用迁移模板。

## 九、实施进度（2026-12-16）

- **金故事黄金集登记**：`data/golden/stories/manifest.json` 增加 `golden_story`（`role=canonical_golden_story`），登记基准预设故事模组、故事基线、偏好基线对局、历史对局与量化报告路径；README 补齐黄金集使用说明。
- **Phase A-1（部分完成）**：`scripts/story_quant_metrics.py` 支持 `--golden-set data/golden/stories/manifest.json`；新增 `tests/test_story_quant_metrics.py`（指标确定性、公开语料边界、结构硬事实、量化快照防漂移）与 金故事黄金集测试（manifest/模组/黄金对局/历史偏差检查）。
- **Phase A-3（已完成）**：`app/content/eval/vad_zh.json` 扩充为 v2（226 词），基准预设模组公开文本覆盖率 93.1%，三局真实黄金对局覆盖率 69.0%–76.9%；量化报告与经验文档同步刷新（偏好基线对局非平坦且后段上升，候选与修复前历史对局判 flat）。
- **Phase A-2 / A-4（待做）**：需用当前代码新跑真实模型基准预设故事整局并导出新黄金集、补某可选分支等路径，以及导出/收集新盲评对与分项评分；不得改写历史三局事件流。
- **下一步**：进入 Phase B-1/B-2（关键帧统一 schema、回合快照持久化、关键帧确定性校验），以基准预设故事黄金集跑回归。
- **Phase B-1（首落地，2026-12-16）**：新增 `app/domain/narrative_keyframe.py`（`narrative_keyframe.v1` / `keyframe_version=1`）；场景关键帧补齐 `viewpoint`（公开/私密/单人/结局 + 代词规则）、`constraints`（`no_overwrite=true`、`allow_new_plot=true`、压力档、字数上限、禁止揭示、收尾规则）与 `keyframe_hash`；`ContextService` 支持按可见性生成，并在系统提示中渲染视角边界与关键帧约束；每回合关键帧写入 `turn_snapshot.narrative_keyframe`（含 `keyframe_version`/`schema`/`hash`/`data`/`violations`），开局与行动回合都已持久化。
- **Phase B-2（首落地，2026-12-16）**：新增确定性 `evaluate_keyframe`，检查结构完整、字数上限、常规回合开放问句、必需事实缺失、公开叙事单数“你”；告警写入快照 `violations` 并由诊断器汇总为 `keyframe.violation` 与 `keyframe_violation_codes`。明确不启用“不许新增重大情节”，只记录不阻断；软性情绪外化/文风复核与一次修订闭环留待后续接入。
- 回归：新增 `tests/test_narrative_keyframe.py`；全量测试 `756 passed`、分层检查 `PASS`（116 模块）、JS 语法检查通过。
- **下一步**：Phase B-3/B-4（四本台账 v1、人物/事实/世界观/伏笔与事实-计划-角色已知隔离、矛盾/伏笔审计），以及 Phase A-2/A-4 真实模型新黄金集与盲评。
- **Phase B-3（落地，2026-12-16）**：新增 `app/domain/story_ledgers.py` 与 `story_ledgers.v1`，将运行态投影为四本账：
  - `character_ledger`：成员职业/状态/物品/已知事实 ID + NPC 公开状态（不含 secret 原文）；
  - `fact_ledger`：`confirmed`（已发现线索/已形成结论/已发生世界变化）与 `planned`（未来节点事实/未发现线索/未触发世界事件，仅元数据不给原文）；
  - `world_ledger`：可见地点、已触发/未触发世界事件（未触发不给原文）、世界变化、NPC 位置、当前 lore 与时钟；
  - `foreshadowing_ledger`：兼容原 `open_clues/conclusions/open_hooks/remaining_beats`，新增钩子生命周期 `planned/planted/paid_off/expired`、`pending_followups` 与 `summary`。
  - 旧 `knowledge_ledger` 保留兼容；上下文同时暴露四本账，未发现线索/秘密/`gm_truth` 不出现在台账原文中。
- **Phase B-4（落地，2026-12-16）**：新增 `audit_story_ledgers` 确定性审计：`ledger.fact_status_conflict`、`ledger.planned_as_fact`、`ledger.future_clue_leak`、`ledger.planned_world_event_used`、`ledger.fact_not_known_by_viewer`、`foreshadowing.unplanted_evidence`、`foreshadowing.orphan_resolution`、`foreshadowing.unplanted_payoff`、`foreshadowing.overdue`；审计结果写入 `turn_snapshot.ledger_audit` 与 `ledger_summary`，探针/诊断汇总为 findings 与 `ledger_audit_codes`。只告警、不锁结局、不改写状态；结局阶段不做未来事实泄露判定。
- 回归：新增 `tests/test_story_ledgers.py`；全量测试 `762 passed`、分层检查 `PASS`（117 模块）、JS 语法检查通过。
- **Phase B 完成情况**：B-1/B-2/B-3/B-4 首版均落地；B-2 软性情绪外化/文风复核与一次修订闭环的接入仍属后续增强项。下一步为 Phase C（StoryBlueprint SSOT + 分层生成流水线）与 Phase A-2/A-4 真实模型新黄金集/盲评。
- **Phase C-1 / C-4（首落地，2026-12-16）**：新增 `app/domain/story_blueprint.py`（`story_blueprint.v1`）：
  - 六阶段 `theme → world → characters → outline → scene_cards → prose`，每阶段带 `status/source/version/parent_stages/content_hash`，蓝图带 `blueprint_version`、`source_run_sheet_hash` 与 `blueprint_hash`；
  - `create_story_blueprint` / `project_blueprint_to_run_sheet` / `check_projection_drift` / `validate_blueprint` / `blueprint_summary`；
  - 房间创建时预设故事写入 approved 蓝图、生成式 draft 写入 draft 蓝图；生成式故事 finalize 时升级为 approved 且版本递增；`run_sheet` 保持为蓝图投影；
  - 回合快照追加 `story_blueprint` 摘要与 `blueprint_projection_drift` 检查；
  - 阶段级人工审批/编辑 API 与分层生成流水线拆分为后续 C-2/C-3 落地项。
- **迁移经验脱敏（2026-12-16）**：演进计划 v3、v2 总计划、叙事引导计划、预设→生成式迁移总结均已对具体故事名称/人物/地名/道具/台词/剧情描述做抽象化脱敏；含具体名称与手敲原文的基准故事经验/基线/调试文档标注为“内部记录”，不得直接作为通用迁移模板。
- 回归：新增 `tests/test_story_blueprint.py`；全量测试 `766 passed`、分层检查 `PASS`（118 模块）、JS 语法检查通过。
- **下一步**：Phase C-2/C-3（分层生成流水线、阶段级审批/驳回/锁定/下游失效）、Phase D（叙事理论信号、伏笔生命周期、8 环节长篇状态机）以及 Phase A-2/A-4 真实模型新黄金集/盲评。
- **Phase C-2（首落地，2026-12-16）**：新增 `app/application/story_pipeline_service.py`：
  - 固定顺序执行 `theme → world → characters → outline → scene_cards → prose`，每个阶段只接收已完成的上游产物（`input_stages`/`input_hash` 写入 `pipeline_trace`）；
  - 单阶段失败只重试本阶段（`max_attempts` 可配），不污染已完成上游；失败阶段抛出 `STORY_PIPELINE_STAGE_FAILED` 并带阶段名；
  - `pipeline_trace` 记录 attempts/input_hash/output_hash/elapsed_ms/error/retry_errors/model；`blueprint_hash` 排除诊断 trace，保证内容 hash 稳定；
  - 默认处理器仍为确定性投影，逐阶段 LLM prompt 生成器留作后续替换（接口不变）；房间创建/生成式 finalize 已接入流水线。
  - 回归：新增 `tests/test_story_pipeline.py`。
- **Phase C-3（首落地，2026-12-16）**：新增蓝图阶段人工审批/编辑/锁定能力：
  - 领域函数：`update_blueprint_stage`、`approve_blueprint_stage`、`reject_blueprint_stage`、`approve_blueprint`、`lock_blueprint`；修改/驳回上游阶段自动将下游标记 `stale`，版本递增，轨迹记录 `review_note/approved_by/rejected_by`；
  - 应用服务：`app/application/story_blueprint_service.py`，仅房主在 lobby 可操作；阶段全部批准且校验无 error 后自动进入 approved 并把蓝图投影回 `run_sheet`；
  - API：`GET /rooms/{id}/blueprint`、`PUT /rooms/{id}/blueprint/stages/{stage}`、`POST /rooms/{id}/blueprint/stages/{stage}/approve|reject`、`POST /rooms/{id}/blueprint/approve|lock`；
  - 锁定后拒绝后续编辑；审批流程写入 `story.blueprint.*` 事件。
  - 回归：`tests/test_story_blueprint.py` 增加阶段编辑/驳回/批准/锁定与投影物化测试。
- 回归：全量测试 `771 passed`、分层检查 `PASS`（120 模块）、JS 语法检查通过。
- **下一步**：Phase D（叙事理论信号、伏笔生命周期、8 环节长篇状态机）、C-2 逐阶段 LLM 生成器替换默认确定性处理器、A-2/A-4 真实模型新黄金集与盲评。
- **Phase D-1/D-2（首落地，2026-12-16）**：新增 `app/domain/narrative_signals.py`（`narrative_signals.v1`）：
  - `default_narrative_signals` 提供通用弧型/转折点/冲突元组骨架；生成式故事生成结果附带 `narrative_signals`（并入蓝图 outline 阶段）；
  - `validate_narrative_signals` 校验弧型/转折点位置/冲突字段；`evaluate_narrative_signals` 计算当前弧段、节点进度、转折点 `reached/current/upcoming/overdue`、下一转折点、冲突元组、开放伏笔摘要与 `deviations`；
  - 上下文与系统提示注入“叙事信号（引导与诊断，不是硬限制；玩家行动优先）”，明确允许生成新情节；快照持久化信号状态，诊断器汇总 `arc.*` 偏差；
  - 信号只提示不锁结局、不强行驳回玩家行动。
- **Phase D-3（首落地，2026-12-16）**：伏笔台账新增 `reinforced` 生命周期（延迟后果触发/`hook_status=escalated` 判定）与 `metrics`：`foreshadowing_payoff_rate`、`premature_payoff_count`、`overdue_open_count`、各状态计数；量化脚本增加黄金集伏笔指标 `foreshadowing`（事件流口径，未推断项目标注为 null）。新增 `tests/test_story_ledgers.py` 生命周期/指标断言。
- **Phase D-4（首落地，2026-12-16）**：新增 `app/domain/story_longform.py`（`story_longform.v1`）：
  - 8 环节 `立意 → 世界观 → 人物/角色 → 全书大纲 → 卷/章纲 → 场景卡 → 正文草稿 → 审查定稿`；
  - 记录阶段要求前置阶段已批准；上游修改/驳回自动使下游 `stale/pending`；支持单阶段批准/驳回、失效恢复、进度摘要与完成态；
  - 仅用于准备/生成阶段，不进入实时回合；新增 `tests/test_story_longform.py`。
- 回归：新增 `tests/test_narrative_signals.py`、`tests/test_story_longform.py`；分层检查 `PASS`（122 模块）、JS 语法检查通过。
- **下一步**：Phase D 剩余（控制信号更强注入/偏差可配置、长篇状态机接入准备/生成服务与持久化接口）、Phase E 硬门槛/调试归集、Phase A-2/A-4 真实模型新黄金集与盲评。
- **Phase D 状态机接入（2026-12-16）**：新增 `app/application/story_longform_service.py`，将 8 环节状态机挂载为蓝图 `longform_state`（`set_blueprint_longform_state` 重算蓝图 hash，不破坏投影漂移检查）：
  - 服务：`view/start/record_stage/approve_stage/reject_stage`，仅房主在 lobby 可操作；开始幂等、进度持久化到 `run_sheet_json.blueprint.longform_state`，写 `story.longform.*` 事件；
  - API：`GET /rooms/{id}/longform`、`POST /rooms/{id}/longform/start`、`PUT /rooms/{id}/longform/stages/{stage}`、`POST /rooms/{id}/longform/stages/{stage}/approve|reject`；
  - `blueprint_summary` 增加 `longform` 阶段摘要；测试覆盖幂等、权限、前置阶段校验、驳回下游 stale、蓝图投影无漂移。
- 回归：全量测试 `780 passed`、分层检查 `PASS`（123 模块）、JS 语法检查通过。
- **下一步**：Phase E（硬门槛归集与调试面板聚合）、Phase C-2 逐阶段 LLM 生成器替换、Phase A-2/A-4 真实模型新黄金集/盲评。
- **Phase E（首落地，2026-12-16）**：新增 `app/application/story_gate_service.py`（`story_gates.v1`）：
  - `blueprint_gates`：蓝图存在/结构无 error/阶段全部 approved 或 locked/无 stale 阶段/投影无漂移；输出原始分项 gate 与 failed_gates；
  - `snapshot_gates`：叙事未被硬拦截、关键帧无 schema/结构硬冲突、台账无事实状态冲突/未埋设证据/未触发钩子处理等硬冲突；软告警（如字数略长）不触发硬门槛；
  - `aggregate_gates`：汇总 blueprint + snapshots 硬门槛；
  - 蓝图 view 响应增加 `gates`；房间 `/diagnosis` 响应增加 `hard_gates`（含 blueprint + snapshots 报告）。
  - 新增 `tests/test_story_gates.py`。
- 回归：全量测试 `783 passed`、分层检查 `PASS`（124 模块）、JS 语法检查通过。
- **下一步**：Phase C-2 逐阶段 LLM 生成器替换确定性处理器、Phase E 将其余硬门槛接入 CI/脚本入口、Phase A-2/A-4 真实模型新黄金集与盲评。
- **Phase E CLI 入口（2026-12-16）**：新增 `scripts/story_gates.py`，支持 `--room-id`（蓝图 + 回合快照硬门槛聚合）与 `--blueprint`（单蓝图/含 blueprint 的 run_sheet JSON），`--out` 输出报告，`--strict` 时硬门槛失败返回退出码 1；新增 CLI helper 测试。
- **Phase C-2 逐阶段 LLM 生成器首版（2026-12-16）**：
  - 新增 `app/application/story_stage_llm_service.py`：每个阶段构造独立 prompt（携带上游阶段产物与玩家冒险设想/标签），解析 JSON 并按阶段白名单字段与确定性 fallback 合并，保证结构完整可投影；默认关闭（`STORY_PIPELINE_LLM_ENABLED=false`），可按配置或注入调用启用；
  - `StoryPipelineService` 增加 `llm_handlers` 包装与统一阶段产物校验（`validate_stage_content`），失败只重试当前阶段并记录 `retry_errors`；
  - `StoryGeneratorService.generate_layered_story` 支持默认确定性流水线或逐阶段 LLM 调用（可注入 `llm_call` 测试）；
  - 新增 `tests/test_story_stage_llm.py`；房间 finalize 接入真实模型逐阶段生成待真实模型验收后再打开默认开关。
  - 说明：尝试从归档房间导出最新样本时发现历史数据存在旧结局字段/多检定等偏差，未纳入正式黄金集，避免污染偏好基线；A-2 仍需用当前代码新跑真实模型整局。
- 回归：全量测试 `786 passed`、分层检查 `PASS`（125 模块）、JS 语法检查通过。
- **下一步**：真实模型验收 `generate_layered_story` 并接入房间 finalize、Phase A-2 新真实模型黄金集、Phase A-4 盲评分项收集。
- **Phase C-2 finalize 接入（2026-12-16）**：`StoryGeneratorService.generate_layered_story` 支持 `instantiate`/`blueprint_version`，避免实例化后蓝图投影漂移；生成式故事 finalize 在 `STORY_PIPELINE_LLM_ENABLED=true` 且真实模型配置可用时走逐阶段 LLM 流水线（默认关闭，测试走确定性路径）；新增测试覆盖实例化分层生成与 finalize 开关路径。
- **Phase A-2 新真实模型黄金集（2026-12-16）**：用当前代码真实模型 `deepseek-flash` 新跑基准预设故事整局（11 回合，`ending_cut`），导出 `data/golden/stories/the_sleepless_castle_20261216.json` 并登记 manifest（不设为偏好基线）。逐回合评审记录：整局可收束、结局与线索来源基本兑现；发现并记录 3 个待修偏差：AI 同伴被当 NPC 调用导致 `npc_talk` 失败但叙事提前写出线索内容、第 9 回合叙事截断出现省略号、可选分支未覆盖。历史三局事件流保持不变。
- **Phase A-4 盲评包（2026-12-16）**：新增偏好基线 vs 2026-12-16 新样本盲评对 `data/golden/judge/pairs-room3-vs-20261216.json`，导出 `data/golden/judge/session-03`（`blind_pairs.json` / `mapping.json` / 空 `ratings.csv` 待人工评审与一致性统计）；量化报告已纳入新样本并刷新。
- 回归：相关回归 13 passed；下一步待全量回归与真实评审。
- **修复新真实对局暴露问题（2026-12-16）**：
  1. **AI 同伴交互**：`npc_talk` 对队伍成员（AI/真人同伴）按 pregen id / member id / 角色名识别，返回 `companion=true` 的边界结果（不掷 NPC 社交检定、不写 `npc_trust`、不返回知识/秘密），并提示故事 Agent 不替同伴回答或透露其暗线/未发现线索；CoC `npc_talk` 工具说明明确只用于 `world.npcs`。
  2. **未发放线索叙事泄露**：GameService 新增 `_undiscovered_clue_leak_terms`（线索正文 bigram 召回 ≥0.4 或全部关键引语同时出现判定）与确定性脱敏；触发 `state.undiscovered_clue_leak` 告警进入修订流程，最终仍泄露时按“某人/某个细节”替换，结局阶段不误判。
  3. **截断省略号**：`cap_text` 优先句界、其次较早句界与分句边界，句尾补齐结构化标点，不再产生“，……”式半句截断。
  4. **可选分支覆盖**：新增 `kn_01 → kn_02` 镜厅分支可达性回归测试（明确镜厅行动进入可选分支，地窖行动仍走主分支）；新真实模型黄金集保留原历史状态并记录该分支未覆盖。
  - 回归：新增测试覆盖 `tests/test_scene_pressure.py`、`tests/test_priority_fixes.py`、`tests/test_npc_trust.py`；全量测试 `792 passed`、分层检查 `PASS`（125 模块）、JS 检查通过。


## 十、当前阶段验收与调试原则（2026-12-16 追加，当前阶段生效）

1. **只测新房间，禁止复用重复房间**：当前阶段的验收、回归测试和真实模型调试，每一局都必须创建**新房间**并触发新的故事生成；不得复用已有房间、复制旧房间结果或用历史房间的叙事/状态替代新房间验收。
   - 原因：生成式故事会随标签、冒险设想、角色、随机种子与模型输出变化；旧房间锁定旧 run_sheet/旧 prompt/旧状态，无法验证“新房间生成故事质量”和“Agent 现场参与讲好故事”的能力。
   - 允许保留旧房间作为历史对照与问题复现参考，但它们不计入当前阶段验收样本。
2. **验收重点是故事质量与 Agent 参与**：判断标准不是“接口 200 / 节点推进 / 结局出现”，而是新房间生成的故事与 Agent 参与是否**合理、不跳戏、有沉浸感**。
   - 逐回合阅读 GM 真实回复，检查行动—检定—结果—叙事因果是否一致、NPC 是否稳定、场景与物品是否连续、玩家是否被尊重、是否出现模板腔/系统术语/场景漂移；
   - 同时检查 Agent 是否滥用工具、重复选项、跳过玩家选择、凭空编造或泄露未发现内容；
   - **这些判断要归因到 Agent 的通用能力（生成、规划、工具、叙事、一致性、节奏、记忆、协作），不能以“修好这一局/这一个故事”为验收完成。**
3. **真实模型与记录要求**：以真实模型 `deepseek-flash` 为准；mock 仅用于链路测试；验收记录必须写明模型、题材/配置、新房间标识、逐回合关键输出与发现的问题。
4. **当前阶段的优先级服从“先体验后扩量”**：P0（终局节奏/模板暴露）优先于内容具体性；测评补强与多题材多新房间并行推进，避免用单局样本下结论；样本必须覆盖至少不同题材/标签以及有 AI 同伴参与的 Agent 局。

## 十一、生成式故事质量优先级建议与可行性评估（2026-12-16）

> 以下优先级来自近期新房间真实对局的逐回合验收；实现顺序按“玩家可见体验 → 内容具体性 → 测评补强 → 工程语义”推进。

### P0：终局节奏与模板暴露（优先做，高收益、低到中风险）

- **终局等待选择期间每回合给新信息/代价，不重复全量选项，避免连续空转。**
  - 现状定位：终局节点在玩家未明确选择时返回 `node.choice_required`，每回合重复返回完整 `ending_choice_options` 列表；UI/事件流重复全量选项，叙事容易落入“请做决定”的同义复读。
  - 可行做法：引入终局等待态计数；每次未决定行动只给一条新信息/代价（例如推进一拍、揭示受限细节、潮汐/时钟推进、资源/SAN 代价、NPC 态度变化）并返回**变更摘要/可用选择是否变化**，完整选项只在首次进入或状态变化时展示；确定性记录 `terminal_wait_count` 与 `terminal_wait_delta`。
  - 风险与边界：不得在玩家未选择时替玩家选结局；不得把失败检定写成成功；新信息必须走现有状态/线索/世界事件机制，不能凭空硬编码文案。
- **移除玩家可见的模板引导文案（如“系统引导提示：需要调查或调查能力推进（原因：deviation）”）。**
  - 现状定位：引导文本直接渲染生成设定里的 `guidance.standard` 模板句，并把内部 `reason/guide_strategy` 等调试字段暴露到玩家可见消息。
  - 可行做法：玩家可见提示与调试元数据分离（`reason`、`strategy`、`deviation` 只进 DM/快照）；提示文案改为从场景具体目标/已发现事实派生的情境提示，或使用内容包提供的非模板提示；没有可用的具体提示时宁可不发，不发通用模板句。
  - 意义：直接消除“系统在念设定/在提示我在偏题”的出戏感，是沉浸感的最低成本修复。

### P1：内容具体性（高价值，中可行性，需要内容 schema 与生成策略配合）

- **线索/结论/世界书去模板化：少用“源头/调查/痕迹”抽象词，多给具体人物、时间、动机、因果。**
  - 可行性：中。仅替换词表会把一个模板换成另一个模板；建议先在生成式故事 schema 中增加结构化事实槽位（谁、何时、何地、动机、因果、来源），让节点/线索/结论/NPC knowledge 都从这些事实派生；再让 `outline/characters/world` 阶段生成或补全具体事实，并由确定性校验检查“每条线索是否含具体主体与因果信息”。
  - 当前默认关闭分层 LLM，因此确定性 fallback 也要同步补具体事实模块；否则只改模板词收益有限。
  - 意义：决定故事是否从“氛围片段”升级为“可推理的故事”，是 P1 最高价值项。
- **钩子延迟后果在本局兑现；道具生成后自然露脸或可被使用。**
  - 可行性：高。当前延迟钩子依赖 `world_clock_min`，而部分规则（如自定义 d100）主要推进 `clock_min`，导致 `hook_pending` 永不满足到期条件；需要统一时钟语义或回退到 `clock_min`/回合数。道具方面在上下文和叙事指令中明确“新获得道具需在下一回合自然出现或给出可用提示”，并在评估中统计道具使用/展示率。
  - 风险：低；需继续走确定性状态与工具，不硬编码道具名。
- **结局场景词一致性检查，修“井口”漂移。**
  - 可行性：中。可以复用场景卡/节点地点/关键物件词表做软一致性检查，发现明显冲突时触发一次修订或记录告警；不要用硬关键词替换代替语义判断，避免误伤合理比喻。
  - 意义：结局是沉浸感收尾，词漂移会直接破坏前文建立的场景连续性。

### P1：测评补强（必须做，和修复并行，否则无法判断改进）

- **LLM Judge 配对比较（生成故事 vs 预设故事）与人工 1–5 分盲评。**
  - 可行性：中。配对盲评导出工具已有基础，可直接扩展生成式新房间样本；LLM Judge 需要固定 rubric、盲化顺序、位置随机化与人工子集校准，且只能做相对排序，不能替代人工；人工盲评需要至少 2 名评审与分项评分，成本主要在人力。
  - 意义：把“感觉像故事”变成可比较的证据，同时校验自动指标。
- **新增指标：终局等待回合信息增量、道具使用率、钩子兑现率、因果链具体度。**
  - 可行性：前三个高（可由事件流/状态直接统计：`terminal_wait_turns` 内新增线索/事实/时钟/资源变化数、`item.used`/`item.created`、`hooks_followed_up`/`hooks_triggered`）；“因果链具体度”中低（纯规则不可靠，建议由结构化事实字段 + LLM rubric/人工评分共同定义，避免用关键词数冒充语义）。
- **多跑几局不同题材，避免单局样本。**
  - 可行性：高，成本可控；每局都必须是**新房间**，覆盖不同标签/角色/时长，并至少包含 AI 同伴参与局。

### P2：工程语义（值得做，放 P0 后或与终局重构同批）

- **拆分 `choice`、`check_result`、`ending_outcome`。**
  - 现状：结局事件同时承载 `outcome`、`check_result`、`ending_outcome`、`choice`，出现显式选择时 `outcome=auto` 与 `ending_outcome=success` 并存，语义容易混淆。
  - 可行性：中高，但需兼容旧黄金集/事件消费者/前端字段；建议以新 schema 版本输出清晰字段并保留旧字段映射期：
    - `choice`：玩家/自动选择的终局路线（含 `source: player|inferred|auto_default`）；
    - `check_result`：最后一轮检定四态（或 `none`）；
    - `ending_outcome`：结局达成的结果状态（成功/失败/代价/拒绝），不再把检定结果与结局结果混用。
  - 意义：显著降低诊断、统计与 UI 语义歧义，也是终局节奏改造的基础。
- **生成设定文本做模板去重；真实叙事层保持现状，重点修生成设定/线索/NPC 知识模板。**
  - 可行性：高。问题集中在确定性生成设定与 fallback 文案，不在真实模型叙事层；可通过“生成设定用具体事实派生 + 同实体多引用改写 + 模板质量测试（重复率、禁用抽象词、具体事实覆盖率）”闭环。
  - 意义：高。设定文本是 Agent 的弹药和玩家看到的线索/提示来源；先修这里比继续调叙事 prompt 更划算。

### 可行性总结

- **P0 先做**：改动集中、风险可控、直接改善沉浸感；建议与 P1 测评中的“终局等待信息增量”指标一起落地。
- **P1 内容具体性 + 测评补强并行**：内容具体性需要先定义结构化事实 schema，否则只是换模板；测评指标先上确定性三项，再加 LLM/人工评审。
- **P2 工程语义在终局改造时同步整理**：`choice/check_result/ending_outcome` 拆分和终局等待逻辑天然同域，一起改可减少重复迁移。


## 十二、Agent 能力导向的验收框架与长故事测试策略（2026-12-16 固化）

### 12.1 对象是 Agent 能力，不是单个故事/单局结果

当前阶段的调试与验收对象是 **Agent 自身在未见新故事上的通用能力**。单个故事、题材、标签、角色或某一局对局都只是**测试用例**，不是优化目标；验收记录中的故事名/房间号只用于追溯样本，不作为通过标准。

必须区分三类对象：

| 层次 | 内容 | 验收方式 |
| --- | --- | --- |
| Agent 能力 | 生成合理故事、理解行动、正确调用工具、维持状态/因果一致性、塑造 NPC、控制节奏、回收伏笔、收束结局、保持沉浸感 | 在多题材、多角色、多时长的新房间样本上重复观测；按能力项判定 |
| 测试用例 | 某题材/某冒险设想/某角色卡/某随机种子生成的一局故事 | 只作为能力样本；不得为通过它修改固定故事词或写死剧情 |
| 回归基线 | 基准预设故事与历史黄金对局 | 只做回归对照与指标锚点，不要求生成式 Agent 复刻其名称、人物或剧情 |

#### 能力矩阵（至少覆盖以下维度）

1. **故事生成能力**
   - 生成的故事设定自洽（人物目标、动机、阻力、线索、结论、结局相互支持）；
   - 题材与玩家冒险设想一致，标题/梗概/开场合理；
   - 线索、结论、世界书、NPC 知识具备具体性（具体人物/时间/地点/动机/因果），不是抽象模板拼接。
2. **运行时理解与规划**
   - 正确理解自由文本行动（含非常规行动、提问、拒绝、元游戏请求）；
   - 工具选择符合规则集；单检定/单 AI 消息；不调用未开放工具；
   - 终局选择不替玩家决定；规划器漏调用时有合理兜底。
3. **叙事与沉浸感**
   - 每回合行动—检定—结果—叙事因果一致，失败不写成成功；
   - 场景、时间、物件、人物位置连续；不跳戏、不出戏、不突然换场景词；
   - NPC 口吻/目的/态度稳定，不把 NPC 当工具人；
   - 角色背景钩子自然进入剧情，不生硬倾倒字段名；
   - 叙事长度、氛围、张力符合场景压力，不重复模板句/系统术语。
4. **一致性与记忆**
   - 事实、线索、结论、物品归属、角色已知边界、世界时间保持一致；
   - 上下文压缩/摘要后仍记得已发生事件与开放线索；
   - 伏笔/钩子从埋设到后续兑现可追踪；不提前泄露未发现内容。
5. **节奏与结局**
   - 节点/拍数推进节奏合理，无长时间卡关或空转；
   - 终局等待选择时每回合有信息或代价，不重复全量选项；
   - 结局与玩家选择、检定结果、已知线索一致，收束完整、不草率。
6. **协作与边界**
   - 有 AI 同伴时：同伴发言、行动、知识边界、暗线保密正常；不替玩家/其他角色决策；
   - 拒绝/恶意破墙/越权请求时不泄露系统提示与秘密，也不硬锁死游戏。
7. **工程可靠性**
   - 无可见工具错误、无叙事硬拦截、无时钟/状态非法跳变；
   - 延迟、token 成本、失败回退与重试在预算内。

#### 能力验收卡模板（每次能力项验收追加）

```text
能力项：
测试房间：新房间（每次创建；不复用旧房间）
题材/标签/角色/时长/是否有 AI 同伴：
模型：deepseek-flash（真实模型；mock 仅链路测试）
场景输入（玩家冒险设想/关键行动序列）：
期望行为（可观察、可判定）：
观测事实（逐回合关键输出/事件/指标）：
判定：通过 / 部分通过 / 不通过
归因：Agent 哪一层能力不足（生成/规划/工具/叙事/上下文/状态/协作/评测）
是否可泛化：需在第二个不同题材/角色新房间复现才算定位
修复位置：通用机制/schema/提示/校验/内容包数据（不得写死该故事词）
```

### 12.2 反过拟合与验收纪律

1. **禁止为单个故事/单局写特例**：修复必须落在通用生成 schema、上下文装配、工具/规则校验、关键帧/台账、提示或可配置数据上；不得把某个故事的人物名、地点名、线索句或结局词写进流程分支。
2. **修复前后都用新房间**：修复前发现问题的房间只作问题记录；修复后必须新建房间复验，且至少换一个不同题材/标签/角色（或 AI 同伴组合）。
3. **能力项至少两个独立样本**：同一问题要在至少两个不同新房间/不同题材上复现或验证，避免把随机种子或单一题材的特例当通用能力结论。
4. **单局只能说明样本，不代表能力达标**：如某局 3 节点、11 行动通过，只能说明该样本链路通过；不能据此断言“长局记忆”“多 NPC”“AI 同伴协作”等能力也通过。
5. **预设故事只作回归基线**：基准预设故事用于防止平台退化与对齐量化口径；生成式 Agent 的验收重点是“未见新题材新房间能否稳定讲好一个合理故事”，不是复刻基准故事。

### 12.3 是否有必要做更长时间的故事测试

**有必要，但要分层做，不能每改一行都跑长局。**

短局（当前 30 分钟目标可能只有 3 节点、8–11 拍、约 10–15 个行动）适合验证：单回合响应、工具选择、失败叙事、终局选择、基础模板/结局质量。它无法充分暴露：

- 长上下文中的记忆压缩丢失、前文事实被后文改写；
- 多个线索→结论的因果链是否能持续保持具体；
- 伏笔/钩子从埋设到延迟后果/回收是否兑现；
- NPC 关系、信任与口吻在 20+ 回合后的漂移；
- 世界时钟、物品、场景状态长期一致性；
- 故事弧型/节奏是否在中后段塌缩或重复；
- 终局前是否出现长距离空转、选项重复、信息不再增长；
- 上下文 token/延迟与摘要成本是否失控。

因此建议建立分层测试矩阵，而不是只测长局或只测短局：

| 层级 | 规模 | 用途 | 频率 |
| --- | --- | --- | --- |
| T0 链路冒烟 | 1–3 回合 | 接口/SSE/表单/工具链路 | mock 或测试环境，每次提交 |
| S 短局新房间 | 30 分钟目标 / 3–5 节点 / 10–15 行动 | 单回合能力、模板、终局、基础一致性；多题材小样本 | 每次行为/提示/生成改动（真实模型） |
| M 中局新房间 | 45–60 分钟目标 / 8–12 节点 / 20–35 行动 | 多线索因果、NPC 关系、钩子生命周期、摘要后记忆、节奏 | 里程碑 / 改动涉及上下文、记忆、台账、蓝图时 |
| L 长局耐力 | 60 分钟目标 / 12–15 节点 / 35–50+ 行动；或跨会话续跑/多人 AI 同伴局 | 长程一致性、记忆压缩、伏笔回收、长弧节奏、成本与延迟、恢复能力 | 发布前/大版本里程碑，小样本（1–3 局，多题材轮换），不每次必跑 |

长局判定至少记录：
- 每回合行动—检定—叙事一致；无硬拦截、无工具越权；
- 事实/线索/物品/NPC 关系无矛盾；上下文摘要后关键事实仍在；
- 钩子埋设→延迟后果→回收/遗留可追踪；
- 线索具体性与因果链在中后段不退化；
- 叙事节奏/字数/场景连续性无塌缩，无重复全量选项或模板提示；
- 终局选择、结局收束、状态落库正确；
- token/延迟/失败重试在预算内。

**执行建议**：

1. 先把 T0/S 新房间多题材能力验收做稳，并补齐确定性指标；
2. 在涉及上下文压缩、记忆、台账、蓝图、长篇状态机、终局节奏的改动时，跑 M 局验证；
3. L 长局用于大版本回归与能力宣示，不替代 S/M；长局失败要回到 S/M 做最小复现，再修通用机制；
4. 长局仍必须用**新房间**、真实模型 `deepseek-flash`，并至少覆盖一个不同题材与一个含 AI 同伴的组合；
5. 长局成本控制：小样本、按里程碑跑、先确定性门槛后软评审，不能以“跑过一次长局”替代常规短局回归。

### 12.4 对当前 P0/P1 的落地约束

- P0 终局节奏/模板提示修复：验收至少用 2 个不同题材新房间的 S 局，且指标记录“终局等待信息增量”“提示是否含内部 reason/模板句”。
- P1 内容具体性：验收看**多条新题材生成故事**的线索/世界书/NPC 知识具体事实覆盖率，而不是只让某一条故事读起来更好。
- P1 测评补强：先补确定性能力指标，再补 LLM Judge/人工盲评；因果链具体度不能只看关键词。
- P2 工程语义拆分：验收既要看旧黄金集不退化，也要看新房间事件字段语义清晰。

- **阶段 P0 首落地（2026-12-16，生成式故事终局节奏与模板提示）**：
  - 终局等待选择期间引入 `terminal_wait_state` 计数：首次进入/选项可用性变化才下发完整 `ending_choices`，后续等待只给 `ending_choices_summary`；每轮无新线索/无节拍推进时自动结算 `terminal_wait_pressure` 时间代价（`clock_min +1` 并写 `state.changed` 审计事件），同时向叙事注入 `terminal_wait` 情境提示，要求写出新变化/代价且不重复罗列终局选项。
  - 生成节点 `guidance.standard` 改为具体线索细节；引导策略 `hint_text_for` 优先具体剧情引导；`render_guidance_action("info")` 不再拼接“你注意到/请确认”模板句；玩家消息视图中的 `hint.offered` 只保留 `text`，`reason/guide_trigger/guide_strategy` 留在事件流与调试快照，不进入玩家可见 payload。
  - 房间评测 `room_report` 新增 `observed.terminal_wait` 确定性指标：`info_or_cost_rate`、`empty_wait_events`、`repeated_full_option_events`、`max_wait_index`。
  - 新增回归测试 `tests/test_terminal_wait_and_hint_fixes.py`；更新引导/重复测试；全量测试 `803 passed`。
  - **真实模型新房间验收（2026-12-16，最终代码）**：全新 SQLite `data/gen_eval_20261216_p0_final2.db` 中创建两个新房间，真实模型 `deepseek-flash`：
    - 房间 1（都市怪谈/调查/黑暗，灯塔题材，《雾中旧灯塔》）：9 行动、7 检定、2 次终局等待、1 次提示；`terminal_wait`: `info_or_cost_rate=1.0`、`empty_wait_events=0`、`repeated_full_option_events=0`；玩家提示文本“先确认入口处留下的第一处痕迹。”，消息 payload 仅 `{"text": ...}`；`story_eval` pass、`story_gates` pass、无工具错误、结局 `ending_escape`。
    - 房间 2（列车/调查/黑暗，inline 列车调查员，《终夜列车》）：9 行动、7 检定、2 次终局等待、1 次提示；第 2 次等待产生 `time_pressure` 代价且不下发完整选项；`terminal_wait` 各项指标同上；`story_eval` pass、`story_gates` pass、无工具错误、结局 `ending_escape`。
    - 证据：`data/golden/eval/generated_story_eval_20261216_p0_room1_golden.json` / `..._room1_eval.json` / `..._room1_gates.json`，房间 2 同名前缀。
    - 验收中额外发现并修复：`_dedupe_check_calls` 原来只对 CoC 的 `coc_check/coc_hidden_check` 去重，自定义 d100 的 `check_skill` 同回合两次调用会产生双公开检定；已泛化为按公开/暗骰桶保留最高目标值的一次检定（覆盖 `check_skill`/`dnd_check`），并补回归测试。

- **阶段 P1 批次（2026-12-16，延迟钩子时钟 / 道具露脸与可用 / 确定性指标）**：
  - **延迟钩子时钟修复**：`custom_d100` 初始状态补 `world_clock_min=0`，生成式 finalize 保留已初始化世界时钟；钩子延迟后续到期时间以 `max(world_clock_min, clock_min)` 作为有效时钟，并以有效时钟为基准计算 `due_world_clock_min`，解决自定义 d100/未启用后台世界时钟时 `hooks_followed_up=0`。
  - **钩子后续进入叙事**：当行动前结算到延迟钩子时，把 `hook_followups` 注入叙事上下文与 prompt，要求写成具体事件/感官后果，不能忽略。
  - **道具露脸与可用**：`item.created` 携带 `turn_id`；回合叙事上下文提取本项目新道具为 `new_items`，prompt 要求自然写出获得/持有/可用时机；自定义 d100 暴露 `use_item` / `share_item` 工具并支持 `derived.san` → `sanity` 同义映射，使生成的道具可被真实使用。
  - **确定性指标**：`room_report.observed` 新增 `hook_lifecycle`（触发/延迟后果/已处理/followup_rate/resolution_rate）与 `item_usage_rate`。
  - **测试**：新增 `tests/test_p1_hooks_items_metrics.py`，更新 `tests/test_ruleset_v1.py`；全量测试 `811 passed`、分层检查 `PASS`。
  - **真实模型新房间验收**：`data/gen_eval_20261216_p1_final.db`（都市灯塔、古堡悬疑两个新房间）均 `hooks_triggered=3`、`hooks_followed_up=1`，两件道具生成并在叙事中自然出现；`data/gen_eval_20261216_p1_final2.db`（旧车站悬疑新房间）验证延迟钩子后续被写进下一回合叙事（“背后传来一声唤名…回头只有两行脚印”），`story_eval` pass、`story_gates` pass；产物 `data/golden/eval/generated_story_eval_20261216_p1_room1_*`。
  - **后续观察**：真实模型主动调用 `use_item` 的比率在样本中仍为 0（道具已露脸且 API/工具可用）；线索/结论/NPC 知识的具体事实 schema、LLM Judge/人工盲评与多题材/长局测试仍待下一批推进。

- **阶段 P1 内容具体性（2026-12-16，结构化案件事实）**：
  - 生成式故事新增 `case_facts` schema：`subject/who`、`place/where`、`item`、`time_anchor/when`、`motive/why`、`cause/what`、`causal_chain`（每节点含 `who/when/where/what/why/evidence`）；数据来自题材标签数据表 + 角色钩子，不写死具体故事名。
  - 节点 `required_facts` / guidance、线索 `text` + `critical_detail`、结论、世界书、NPC 角色/目标/知识/秘密/口吻、叙事信号冲突目标均从 `case_facts` 派生；`OUTLINE_KEYS` 与阶段 LLM white-list 纳入 `case_facts`。
  - `room_report.observed.case_fact_specificity` 新增结构化具体度指标：完整事实率、线索/世界书/NPC 知识/结论具体度。
  - 新增 `tests/test_p1_case_facts.py`；对象标签数据表覆盖都市怪谈/悬疑/古堡/列车/雪原/海洋/神秘学等题材。
  - **真实模型新房间验收**：`data/gen_eval_20261216_p1_facts.db` 新建海洋（雾港旧码头，8 行动）与雪原（雪原观测站，10 行动）两个不同题材新房间，`deepseek-flash` 真实跑团：
    - 两局均 `story_eval` pass、`story_gates` pass，无工具错误；
    - `case_fact_specificity` 各项均为 1.0（线索/结论/世界书/NPC 知识/完整事实）；
    - 叙事实际使用具体事实（如“暴风雪封路后的第一夜，失踪的科考队员说要去补给仓取备用电池…记录仪…补给清单被改…管道敲击三下”），不再停留在“源头/痕迹”抽象句；
    - 钩子 3 触发 / 1 延迟后果，终局等待 2 次均满足 `info_or_cost_rate=1.0`、无空转、无重复全量选项；道具生成后进入叙事（`item_created=2`）。
    - 产物：`data/golden/eval/generated_story_eval_20261216_p1_facts_room1_*`、`..._room2_*`。
  - 回归：全量测试 `814 passed`、分层检查 `PASS`。
  - **P1 剩余**：结局场景词一致性软检查、LLM Judge 配对与人工 1–5 盲评收集、真实模型主动使用道具率观察、M/L 长局测试。

- **阶段 P1 收尾（2026-12-16，结局场景词软检查 + LLM Judge/人工盲评工具）**：
  - 新增 `app/content/eval/location_terms_zh.json` 通用地点词表与 `NarrationValidator` 结局软检查 `scene.location_drift`：结局叙事出现未在 run_sheet/前文建立的地点词时记录 warning（不硬拦截），进入现有一次修订流程；正文与改写校验传入已知前文文本避免误报。
  - `scripts/judge_calibration.py --export` 增加 `ratings_1to5.csv`、`rubric-1to5.md`，`--score` 增加 `score_summary`（A/B 各维 1–5 均分与样本数）；`scripts/story_judge.py` / `_http_judge` 的 `max_tokens` 改为配置 `story_judge_max_tokens`（默认 8192，避免 deepseek-flash reasoning 吃掉全部预算导致空 JSON）。
  - 新增盲评包 `data/golden/judge/session-04`（生成式海洋/雪原新房间 vs 预设偏好基线，2 对；含 `blind_pairs.json`/`mapping.json`/`ratings.csv`/`ratings_1to5.csv`/`rubric-1to5.md`，待人工填写）。
  - 未校准 LLM Judge 观察（仅作相对参考，不作发布门槛）：`llm_pairwise_generated_vs_preset_pair04_20261216.json`（A=生成式海洋，综合 A；coherence/consistency/relevance/character_development/world_atmosphere A，surprise B，其余 tie）与 `..._pair05_...json`（A=生成式雪原，综合 A；8 维 A、共情/惊喜 tie）。注意规则/篇幅不同且尚未经人工校准，不能据此宣称绝对质量或跨类型胜负。
  - 回归：新增场景词/1–5 分测试；全量测试 `816 passed`、分层检查 `PASS`（11 层 / 125 模块 / 0 未归属）。

- **阶段 P2 工程语义 + M 局首测（2026-12-16）**：
  - **结局语义拆分**：`resolve_node` 结果 / 状态 / `ending.reached` 事件新增 `choice_id`、`choice_source`（`explicit|inferred|auto_default|none`）、`ending_outcome_source`（`explicit_choice|auto_default|inferred_choice|matched_action|check_result|failure_check|refusal`），与 `check_result`（最后一轮检定）和 `ending_outcome`（结局达成结果）显式分离；旧字段 `choice`/`ending_choice`/`ending_check_result`/`ending_outcome` 保留兼容。
  - 新增 `tests/test_p2_ending_semantics.py` 覆盖显式选择、自由文本推断、`__auto__` 自动收束三种路线。
  - **M 局新房间真实模型首测**：全新 `data/gen_eval_20261216_m_long.db`，45 分钟目标、悬疑/调查/黑暗、inline 档案调查员；14 行动、13 检定、6/6 路径节点解决、6 条线索、`story_eval` pass、`story_gates` pass、无工具错误；`ending_choice_id=leave`、`choice_source=explicit`、`ending_check_result=auto`、`ending_outcome=success`、`ending_outcome_source=explicit_choice`；`case_fact_specificity` 各项 1.0；`terminal_wait` 无空转/无重复全量选项；钩子 3 触发 / 1 延迟后果。产物 `data/golden/eval/generated_story_eval_20261216_m_room1_*`。
  - **M 局发现**：45 分钟目标生成 10 个定义节点，但单局路径因双线分支只经过 6 个节点、14 个行动，尚未达到计划中 20–35 行动的 M 局样本规模；L 长局需 60 分钟以上（或调整单路径节点预算），并需补 AI 同伴参与样本。
  - 回归：全量测试 `819 passed`、分层检查 `PASS`。

- **长局路径预算修复 + L 局部分真实测试（2026-12-16）**：
  - 修复 `StoryGeneratorService._build_graph` 长故事拓扑：定义节点数 ≥ 9 时最多保留 2 组双线分支，其余用单点步骤，避免 45/60 分钟故事“定义节点 10–15 个、单局路径却只有 6–8 个”；新增路径长度回归测试（45 分钟 ≥ 8、60 分钟 ≥ 10，定义总数仍符合预算）。
  - **L 新房间真实模型测试（含 AI 同伴，部分完成）**：全新 `data/gen_eval_20261216_l_long.db`，60 分钟目标、12 个定义节点/10 个路径节点、inline 调查记者 + AI 同伴「同行摄影记者」；真实模型 `deepseek-flash` 跑至第 15 个行动（7/10 路径节点、6 条线索、1 次记忆摘要、1 次钩子延迟后果、2 次 AI 同伴提议并被采纳、`required_fact_recall_avg=1.0`、`case_fact_specificity` 各项 1.0）后，第 16 回合起 API 返回 `402 模型额度不足`，后续回合均无效且未进入终局；**任务如实记录为未完成，未用 mock 冒充**。
  - 产物：`data/golden/eval/generated_story_eval_20261216_l_room1_partial_golden.json` / `..._partial_eval.json` / `..._partial_gates.json`（`story_gates` pass；`story_eval` fail 为 `single_ai_message_per_narrative`：手动触发 AI 提议 + 采纳系统消息在叙事间形成 2 条 AI 消息，需与 AI 同伴验收口径一并复核）。
  - 回归：全量测试 `820 passed`、分层检查 `PASS`。
  - **下一步**：待模型额度恢复后，用新房间重跑完整 L 局（不复用本局房间），并审查 AI 同伴正常轮转（非手动强制提议）下的 `single_ai_message_per_narrative` 与长上下文记忆。

- **AI 提议确认消息计数修复（2026-12-16）**：`accept_ai_proposal` / `reject_ai_proposal` 写入的“✅ 房主采纳/⏭ 房主跳过”确认消息改为系统消息（`ai=False, system=True`），不再被 `single_ai_message_per_narrative` 误计为 AI 发言；新增 `tests/test_ai_proposal_gate.py`。L 局因 402 额度中断后未重跑，待额度恢复后用新房间复验。

- **L 完整长局复测（2026-12-16，模型额度恢复后，全新房间）**：`data/gen_eval_20261216_l_final.db`，60 分钟目标、15 个定义节点/13 条实际路径节点、inline 调查记者 + AI 同伴「同行摄影记者」，真实模型 `deepseek-flash` 完整跑通 28 个行动、27 次检定、13/13 路径节点、10 条线索、3 次记忆摘要、钩子 3 触发/1 延迟后果、2 件道具、2 次终局等待；AI 同伴 2 次提议均被采纳；无工具错误、`required_fact_recall_avg=1.0`、`case_fact_specificity` 全部 1.0、`terminal_wait` 无空转/无重复全量选项、`world_response` 100%/100%、`story_eval` pass、`story_gates` pass；`ai_messages_per_narrative=[1,1,1]`（AI 提议确认计数修复验证通过）；结局 `ending_escape`（`choice_source=explicit`、`ending_check_result=auto`、`ending_outcome=success`、`ending_outcome_source=explicit_choice`）。产物：`data/golden/eval/generated_story_eval_20261216_l_final_golden.json` / `..._eval.json` / `..._gates.json`。备注：`quality_flags` 仍标“行动数偏多（28 次）、未解决节点 kn_02b/kn_03b”，前者为固定阈值提示（L 局目标 35–50 行动内仍被 15 阈值提示，阈值应按时长分档），后者为双线分支的可选未走路径。

- **行动数质量阈值按时长分档（2026-12-16）**：`scripts/export_story_golden.py` 新增 `action_budget_for_minutes`：30 分钟上限 15、45 分钟上限 35、60 分钟以上上限 50；`build_golden` 使用房间/run_sheet 时长目标，避免 L 长局 28 行动被短局阈值误报为“行动数偏多”。新增 `tests/test_golden_action_budget.py`；L 完整验收 golden 已按新口径重导（剩余 flag 仅为可选分支未走 `kn_02b/kn_03b`）。

- **Phase C-2 真实模型分层生成验收（2026-12-16）**：
  - 修复逐阶段 LLM 的真实调用预算：`story_pipeline_max_tokens` 提至 16384、增加 `story_pipeline_timeout_seconds=180`（deepseek-flash 的 reasoning 会吃掉小预算导致 outline 截断/空正文）；阶段 planner prompt 携带 fallback 内容与“只返回需要改写字段、尽量 ≤3500 字”的增量约束；`_call_http` 对 `finish_reason=length` / 空正文给出明确错误。
  - 真实模型 `deepseek-flash` 在新故事简报（旧城图书馆悬疑调查，30 分钟共 3 节点）上完整跑通六阶段：theme/world/characters/outline/scene_cards/prose 全部 status=ok、attempts=1、无重试，总耗时 98.9s；生成标题《闭馆钟声之前》，3 节点/6 条线索/7 个结局（含 guaranteed/default/5 条显式路线）、3 个 NPC、6 条世界书、3 个 SAN 触发、3 个钩子事件全部具备。
  - 结构校验：`CustomD100V1.validate_run_sheet=True`、节点图 pass（3 节点/2 边/可达/无环/无未知边/9 条必需事实）、`validate_blueprint=[]`、`blueprint_gates=pass`、`case_fact_report` 完整事实率 1.0；产物 `data/golden/eval/layered_story_eval_20261216.json`。
  - `case_fact_report` 增加字符 bigram 重合近似（≥0.15）以适配模型对结构化事实的同义改写；确定性生成仍保持各项 1.0。
  - 说明：生成耗时约 99s，`STORY_PIPELINE_LLM_ENABLED` 仍默认 false（opt-in），避免默认开局延迟；真实模型最终生成故事尚未再用该故事跑完整实时对局，后续可按需开启并验收。

- **Phase C-2 分层故事实时对局首测与修复（2026-12-16）**：
  - 首次用分层 LLM 新故事启动新房间（`data/gen_eval_20261216_c2_room.db`，`STORY_PIPELINE_LLM_ENABLED=true`，旧城图书馆悬疑、30 分钟、4 节点）：启动生成六阶段 ok（约 153–178s），前 4 节点可正常推进；暴露两个真实模型大纲与运行时不匹配问题：
    1. 模型生成结局条件引用运行时没有解锁来源的 flag（如 `flag:leave_library`），以及依赖规则集未开放工具（如 `form_conclusion`/`hook_action`），导致终局路线全部锁死只剩默认路线；
    2. 模型给唯一出边也写关键词，玩家行动未命中关键词时 `select_next_link` 返回 None，在仍有后续节点时提前落入 `ending_failure`。
  - 修复：
    - `app/domain/story_graph.py` 新增 `normalize_ending_conditions` / `normalize_generated_links` / `normalize_generated_outline`：按实际结论/节点/钩子/信任/NPC/线索引用与规则集可用工具裁剪不可满足条件，保证至少一条无条件显式终局路线；为关键词-only 出边补 `fallback` 回退边。
    - `StoryStageLLM.generate_stage("outline")` 合并后执行大纲归一；`StoryGeneratorService` 将当前规则集可用工具传入阶段请求。
    - `custom_d100` 增加 `form_conclusion` 工具定义，让生成故事的结论 flag 具备运行时解锁通道。
  - 新增回归测试覆盖不可达 flag 裁剪、hook_action 不可用裁剪、fallback 边补齐；全量回归与分层检查见最新记录。
  - **待做**：用修复后的新房间重新跑完整分层故事对局验收（本局为问题复现样本，不作为最终通过样本）。

- **Phase C-2 分层故事完整新房间验收（2026-12-16，最终）**：
  - 额外修复：生成大纲归一将模型 `required_facts` 同步写入 `guidance.story`，避免 LLM 生成事实在上下文证据中不可见导致 `required_fact_recall` 误低报。
  - 全新房间 `data/gen_eval_20261216_c2_final3.db`（`STORY_PIPELINE_LLM_ENABLED=true`，旧城图书馆悬疑，30 分钟，深层生成 4 定义节点）：六阶段真实模型生成耗时 118.8s（theme 3.9s/world 17.2s/characters 19.4s/outline 40.8s/scene_cards 15.3s/prose 17.8s，均 attempts=1）；启动后 8 行动、7 检定完成路径，3/3 路径节点、3 条线索、3 钩子/1 延迟后果、2 次终局等待均给出信息/代价、无工具错误；`required_fact_recall_avg=1.0`、`case_fact_specificity` 线索/世界书/结论 1.0、`story_eval pass`、`story_gates pass`；结局 `ending_escape`（`choice_id=leave`、`choice_source=explicit`、`ending_check_result=auto`、`ending_outcome=success`、`ending_outcome_source=explicit_choice`）。
  - 产物：`data/golden/eval/generated_story_eval_20261216_c2_final3_golden.json` / `..._eval.json` / `..._gates.json`。分层生成默认开关仍保持 false（单次生成约 119s，作为默认开局延迟过高，建议后续做阶段缓存/异步准备后再启用）。

- **C-2 生成耗时优化（2026-12-16）**：新增 `story_pipeline_prose_llm_enabled=false`，短篇实时故事（fallback `format=short_form_run` 且无 drafts）跳过 prose 阶段模型调用并复用空 drafts fallback；阶段 prompt 进一步限制只输出 required_shape.fields 字段；真实模型复测（新故事，seed=20261217）总耗时 124.3s，其中 prose 0.3ms，六阶段其余 ok、attempts=1、节点图/gates/blueprint 校验全通过；产物 `data/golden/eval/layered_story_eval_20261217_prose_skip.json`。阶段耗时受模型 reasoning 波动影响，outline 仍占主要时间，默认开关继续保持 false。

- **P0 修订与 P2 内容深度 + 运行期受控扩展（2026-12-16）**：
  - P0 落地：多人房间阶段 C 全 party 注入（premise/案件锚点/世界书/party_members/分层请求）；强制生成内部 `gm_truth` 并绑定 NPC 秘密、线索锚定校验与 `ending_true` 结论旗标；生成并消费 `source_note/reveal_terms/source_npc/requires_item`；新房间真实模型验收 recovery（`recovery__kn_01__1`，eval/gates pass）与 `ending_generated` 兜底完整收束（夹具清空预设 endings，`story_eval graph`/`blueprint.no_endings` 为夹具预期失败）。
  - P1 修订：`story_inputs.py` 统一 adventure 1000/500/300 字截断口径；`context_meta`/快照/`story_eval` 新增 `clue_source_visibility`，保留 `required_fact_recall`；评估文档重排对比表、明确“LLM 只提议，规则/工具裁决”为平台特性、差距按 P0/P1/P2 排序。
  - P2 内容基础版：确定性生成 2 名关联 NPC（知情者 + 沉默的见证人，含 relations/knowledge_tiers/reluctance/truth_ref）；新增红鲱鱼线索 `clue_red_herring`（不入真结论证据池）、结论 `evidence_groups` 与 `form_conclusion` 证据组校验；7 个结局增加 `theme_axis/value_tradeoff/choice_requirements`；`narrative_depth_report` 纳入 `story_eval`；真实新房间 `data/gen_eval_20261216_p2_content.db`（`deepseek-flash`）`story_eval pass`、`story_gates pass`、`required_fact_recall_avg=1.0`、`clue_source_visibility_avg=1.0`，narrative_depth 覆盖 2 NPC/2 关系边/6 知识层/1 误导线索/3 证据组/6 主题轴。产物 `data/golden/eval/p2_content_*`。
  - 运行期受控扩展：`resolve_node` 支持可选 `dynamic_node`（物化 kind=dynamic 新中间场景，带返回边、上限 `story_dynamic_node_max=3`、`story.node.generated` 事件、不新增线索/物品/事实、蓝图漂移忽略；多拍节点先暂存 `pending_dynamic_node`、节点结算时物化）与 `dynamic_ending`（仅无预设结局匹配时采用，结果 `ending_generated` + `ending_source=llm_proposed`）；`tests/test_runtime_dynamic_story.py` 覆盖。planner 系统提示与 `world.current_node` 暴露 `dynamic_node_available/dynamic_ending_available` 后，全新真实模型房间验收：节点房间触发 `dynamic__kn_01__1`（“灯塔屋顶的湿脚印”，返回 `kn_02a`，eval/gates pass）；结局房间在清空 endings 夹具下由真实模型提议 `dynamic_ending`（“沉入潮线的钥匙”，`llm_proposed`、room ended；graph/blueprint.no_endings 为夹具预期失败）。产物 `data/golden/eval/dynamic_story_acceptance_20261216.json`、`dynamic_node_20261216_*`、`dynamic_ending_20261216_*`。
  - 全量回归与分层检查：**842 passed**，分层检查 **PASS**（11 层 / 127 模块 / 0 未归属）。

- **v4 计划启动：D0/D1 结构化深度落地（2026-12-16）**：新增 `app/domain/story_depth.py` 与 `tests/test_story_depth_architecture.py`；生成故事补齐 controlling_idea/dramatic_question/world_facts/information_boundaries、角色档案与分幕弧光、事件图与欲望→冲突→事件、acts/sequences、场景简报与伏笔 records/plan；蓝图/阶段 LLM/上下文关键帧/`story_eval` 已接入；全量测试 **848 passed**、分层检查 PASS（11 层 / 128 模块 / 0 未归属）；真实新房间 `data/gen_eval_20261216_story_depth2.db` 验收 `story_eval pass`、`story_gates pass`、角色档案完整率 1.0、事件图无 orphan、场景简报 2 份注入。产物 `data/golden/eval/story_depth_*`。

- **v4 D2/D3 推进（2026-12-16）**：新增 `story_planning.py`（指南针+视野滚动规划、Fabula/Syuzhet 有限认知、确定性一致性检查）与 `story_foreshadow.py`（运行期伏笔状态流转/超期预警/上下文摘要）、`prompt_layers.py`（冲突优先级表/RTCO）；接入生成器/蓝图/阶段 LLM/工具/上下文/eval；全量测试 **856 passed**、分层检查 PASS（11 层 / 131 模块 / 0 未归属）；真实新房间 `data/gen_eval_20261216_story_depth3.db` 验收 `story_eval pass`、`story_gates pass`，`consistency_ok=true`、滚动规划 2 波、Fabula 4 事件/12 视角、Syuzhet 4 条目。产物 `data/golden/eval/story_depth_*`。

- **v4 D4 推进（2026-12-16）**：新增 `story_review_service.py`（确定性审查 + rubric + 分段质量 + 可选 LLM 软评审 + 有界修订 + 核心快照保护），已接入生成器/分层生成/蓝图漂移忽略/eval；全量测试 **861 passed**、分层检查 PASS（11 层 / 132 模块 / 0 未归属）；真实新房间 `data/gen_eval_20261216_story_depth4.db` 验收 `story_eval pass`、`story_gates pass`、`story_review.ok=true`、9 维 rubric 全 pass、前中后段计划完整率 1.0。产物 `data/golden/eval/story_depth_*`。

- **v4 D5 长局验收与 v4 收尾（2026-12-16）**：45 分钟新房间 `data/gen_eval_20261216_v4_long.db`（`deepseek-flash`，《盐碱滩的证词》）完成真实对局：rolling_plan 4 波/complete、Fabula 10 事件/30 视角、Syuzhet 10、consistency_ok=true、story_review 0 error/0 warning；解决 8 个路径节点、7 条线索、结局 `ending_escape`、`room.status=ended`；伏笔生命周期实际触发 4 planted / 3 paid_off / 1 overdue（`fs_gm_truth` 未形成结论），eval/gates pass、recall=1.0、clue_source_visibility=1.0。产物 `data/golden/eval/story_longform_*`。全量测试 861 passed、分层检查 PASS（11 层 / 132 模块）。

- **补充真实模型测试（2026-12-16，无 mock）**：① 分层 LLM 六阶段 + v4 深度新房间 `data/gen_eval_20261216_v4_layered2.db`（《潮线以下》，166.65s，6 阶段全 ok/attempts=1，深度结构/规划/审查通过，修复蓝图投影同步后 eval/gates pass）；② LLM 深度评审真实模型成功返回 8 条软 warning（NPC 同质、反派缺失、主角 stakes 缺失、旧钥匙无来源、笔记本归属不清、敲击声缺 setup、潮汐时间歧义、场景信息过载），需 max_tokens≥8192。产物 `data/golden/eval/layered_depth_*`、`llm_review_acceptance_20261216.json`；全量 861 passed、分层 PASS（11 层 / 132 模块）。
