# 故事质量门禁、房间交互简化与动态分支演进计划（2026-12-28）

> 背景：v6 真实模型基线 run 20 一致性修订 6/6 `applied`，但通过率仍为 1/6（84.44 分）；
> 4/6 失败来自占位模板残留（NPC 知识/隐藏身份/欲望、SAN 机制与失败后果），1/6 为真实语义矛盾。
> 同时，房间交互仍以长叙事 + 自由文本为主；dynamic 节点只能在有既有后续边时插入单个临时场景。
>
> 目标：在不限制玩家想象力的前提下，提高生成质量门禁、简化故事/事件交互，并把运行期
> 自由行动扩展升级为可控、可回放、可返回主线的动态分支。

## 一、总体原则

1. **门禁只约束事实、状态与结构，不约束玩家意图**：
   - 生成期门禁检查"是否具体、是否自洽、引用是否可解析、核心结构是否完整"；
   - 运行期门禁只做工具前置校验与状态不变量校验，不用关键词白名单限制玩家行动；
   - 剧本外行动应被接住（判定/代价/动态分支），而不是被拒绝。
2. **不静默用模板兜底冒充内容**：
   - 缺具体事实时应从已有故事事实派生，派生不了就显式失败并定向重生成；
   - 禁止把"失踪者/核心现场/现场痕迹被人为整理过"等通用占位句写进玩家可见内容。
3. **交互轻量**：普通回合输出"短叙事 + 少量可点击动作 + 始终可自由输入"，不是整段环境描写。
4. **服务端是唯一事实源**：分支扩展、对话、动态节点都只能通过受校验工具/事件修改状态，可回放。

## 二、阶段 0：确定性生成门禁与占位根因修复（P0）

### 2.1 目标
消除占位模板和结构性矛盾造成的失败，不允许它们进入评测/房间；不改变评判门槛。

### 2.2 改动点
- **禁止占位值向下游传播**（`app/domain/story_depth.py`、`story_generator_service.py`）：
  - 判定 `case_facts` 是否为占位（`失踪者/相关者/核心人物`、`主要现场/核心现场`、
    `现场遗留物`、`现场痕迹被人为整理过`、`有人刻意隐瞒真相`）；
  - 缺失/占位时优先从 `gm_truth`、`premise`、已有线索/节点事实派生具体主体/地点/动机/原因；
  - 派生失败时标记为 `story_gate_failed`（附明确原因），由调度方定向重生成或显式失败，
    **不再回落为通用模板句**。
- **阶段后门禁**（生成器 / 回归生成入口统一调用）：
  - `outline` 后校验 `case_facts` 具体性、线索/节点/结局 ID 与拓扑闭合、结局可达；
  - `characters` 后校验 NPC 禁止模板占位句、知识边界/来源一致；
  - `world`/`outline` 后校验 SAN `mechanism_ref` 可解析、时间线与时钟语义一致；
  - 道具持有路径/`setup_node` 唯一；
  - 新增 `tests/test_story_generation_gates.py`，覆盖占位阻断与定向修复。
- **失败码保持严格**：不放宽 rubric/硬门槛；既有 `quality_repairs` 只做确定性归一转录，不掩盖根因。

### 2.3 验收
- 单测全过；
- 真实模型小规模复测（先 1 样本/用例）中，占位类失败码（`template_placeholder_*`、
  `npc.generic_knowledge_field`、`san.generic_failure_consequence`）为 0；
- 再跑足量基线/active（建议 ≥4 样本/用例）确认通过率与平均分提升。

## 三、阶段 1：房间交互简化（P1）

### 3.1 目标
玩家与故事/事件的交互以"短、清晰、可点"为主，同时保留自由输入想象力。

### 3.2 现状缺口
- `ActionOptionAgent` 只读取最近一段叙事（`narration[-3000:]`），不读取当前节点、可见线索、
  NPC、道具与检定结果，选项质量不稳定；
- 行动建议在前端仅"填入输入框"（`GameStage.tsx` / `static/app.js`），不是真正一键交互；
- 叙事提示词有字数上限（常规 100–200 字、高压 50–100 字，硬上限 100/180/280/320），
  但没有把"叙事结果"与"可交互动作"结构化区分。

### 3.3 改动点
- **结构化交互块**：回合结果增加
  `interaction: {summary, prompt, options:[{label, kind, target}], entities:[...]}`：
  - `ActionOptionAgent` 输入改为**可见状态投影**（当前节点摘要、已发现线索、在场 NPC、
    背包/场景道具、最近检定结果、压力）+ 当前叙事，不注入隐藏真相；
  - 输出 2–4 个短动作（≤20 字），点击直接执行同一行动管路；标签不剧透结果；
  - 始终保留自由文本输入，自由行动不被选项取代。
- **实体可交互**：侧栏/场景中的 NPC、物件、线索、道具可一键生成简单动作
  （观察 / 交谈 / 使用 / 前往），映射为普通行动文本。
- **叙事收敛**：
  - 普通回合强制"结果 + 反应/代价 + 交互入口"，环境铺陈最多一个感官细节；
  - 保留现有压力硬上限，补确定性检查（过长截断已有 `cap_narration`，但提示词与结构需配合）；
  - 特殊决策/暗线/终局沿用按钮选项，与普通行动统一样式。
- **双前端同步**：`web/src/components/GameStage.tsx` 与 `app/static/app.js`；
  API/视图字段兼容旧客户端（无 `interaction` 时仍显示文本与输入框）。

### 3.4 验收
- 单测覆盖选项生成输入含可见状态、无隐藏信息泄漏、点击映射行动文本、自由输入不被阻断；
- 真实模型对局：普通回合叙事在压力上限内，交互块 2–4 个动作可执行且不提前泄露秘密；
- 端到端旧版与 React 各跑一轮（含桌面/移动布局不溢出）。

## 四、阶段 2：动态分支与自由行动扩展（P2）

### 4.1 目标
玩家提出剧本外地点/对象/目标时，系统有受控、可返回、可审计的处理方式；
动态模式不再只是模型偶发提议的单个空壳节点。

### 4.2 现有基础与限制
- 已有 `dynamic_node`：`resolve_node` 可选提议 → `materialize_dynamic_node`
  （`app/application/replan_service.py:292`）生成 1 拍临时节点，写 `session_overlay` 与
  `story.node.generated` 事件，不新增线索/物品/事实，最多 3 个，解决后返回既有目标；
- 限制：要求 `original_link is not None`；完全依赖模型在规划中主动填 `dynamic_node`；
  内容无后续节点/持久后果；无确定性离题触发；无分支 resume 语义。

### 4.3 推荐架构（已采纳）：分支委派（主 agent 挂起，不永久抛弃）

1. **触发**：
   - 确定性前置判断：玩家行动指向新地点/新目标、当前节点无法匹配 link，或 GM 规划明确
     标记离题；不满足时走普通判定/恢复路径；
   - 受预算约束：分支深度/节点数/每房间分支数/回合数上限（配置化）。
2. **上下文注入**：
   - 构建**分支上下文快照**（只含必需、按可见性裁剪）：故事前提/基调/规则、
     GM 真相（GM-only）、世界硬事实、时间线、当前锚点节点与返回契约、已发现线索/道具/
     状态（clock/pressure/flags/SAN 等）、在场 NPC 公开与已知信息、玩家原话；
   - 约束：不得修改核心 `case_facts`/既有线索/结局/主线节点拓扑；默认只允许
     分支局部实体与临时后果；需要改变主线事实时必须回到原主持流程审批。
3. **分支执行**：
   - 进入分支模式时，**主线推进冻结但状态保留**；由分支 agent/分支规划器基于快照生成
     1–3 个分支节点（含返回边/出口条件），写入 overlay 并记录 `branch_id/anchor/return_to`；
   - 分支节点可多拍、可嵌套（受深度上限）；所有节点仍需通过服务端工具校验与事件落库；
   - 分支内叙事/工具建议复用同一 GM 叙事与规则管线（不引入第二套规则/状态源）；
   - 玩家在分支内可随时明确返回，或到达出口自动回到锚点/原目标。
4. **恢复主线**：
   - 退出分支时汇总分支结果（发生了什么、消耗/获得、临时 flag/clock 变化、可见摘要），
     合并到主线状态/overlay；
   - 原主持上下文只注入**分支摘要**而非全部对话，继续原节点/原目标；分支完整记录保留
     在事件/overlay 供回放与审计。
5. **失败兜底**：
   - 分支生成失败不卡死：给最短过渡场景或明确"回到主线"出口；
   - 不静默伪造新线索；如分支不可用，退回普通技能检定 + 短叙事。

### 4.4 对"进入动态节点时接入新 Agent 注入上下文、抛弃原 Agent"的评估

**结论（2026-12-28 采纳）：作为"临时委派/隔离"可以接受；作为"永久抛弃原 Agent 与其上下文"不可接受。**
本计划正式采用"分支 Agent 临时委派 + 主线主持挂起/恢复"方案，并按下一节将其纳入统一评测与
Token 用量账本；不采用永久替换原 Agent 全局主持的形态。

| 方式 | 结论 | 原因 |
| --- | --- | --- |
| 进入分支时挂起主 agent/主线推进，注入裁剪后的分支上下文，由分支 agent 生成分支节点；退出后合并摘要恢复主 agent | **推荐/可接受** | 上下文隔离、分支专注、主线状态/事实/秘密仍由原管线约束，可返回可审计 |
| 分支 agent 完全接替后续全局主持，抛弃原 agent 上下文与约束，直接生成主线和结局 | **不可接受** | 事实/秘密漂移、主线节点与结局可达性破坏、NPC/物品/可见性失忆、风格割裂、无法回放与恢复 |
| 分支 agent 只做"节点计划器"，叙事仍由同一 GM 管线消费分支节点执行 | **最稳妥** | 保持单一叙事/工具/状态管线，降低实现风险；可作为第一阶段落地形态 |

必须满足的前提条件：
- 分支 agent 权限受限：只写分支 overlay/临时状态，不改核心事实签名，不直接发主线证据/结局；
- 上下文必须裁剪且完整：可见性/暗线隔离、当前状态、返回锚点与出口契约缺一不可；
- 主 agent 是"挂起"不是"删除"：退出时用分支摘要回注恢复，保留原始状态；
- 所有分支生成/返回/拒绝写事件，可回放、可调试、有预算上限。

### 4.5 验收
- 单测：离题检测/触发、上下文快照裁剪（不含他人暗线/隐藏真相）、分支节点物化与上限、
  返回锚点与主线恢复、结果摘要合并、核心签名不变、失败兜底；
- 真实模型：剧本外行动成功进入分支并在限定回合内返回主线；无核心事实篡改/秘密泄漏；
- 观测：分支进入率/完成率/返回率/平均回合/额外 token（走 `llm_usage_record`）/玩家反馈。

### 4.6 分支 Agent 评测与 Token 用量监测（已纳入）

#### 4.6.1 Agent 标识与接入位置
- 注册独立 Agent 主体 `branch_agent`（新增 agent registry / 反馈主体枚举时与
  `host_agent`、`story_agent`、`ai_player_agent`、`character_agent` 同级）；
- 分支计划/分支叙事/分支摘要调用分别记录用途：
  `branch_agent:plan`、`branch_agent:narrate`、`branch_agent:summary`；
- 相关产物保留 `branch_id`、`anchor_node_id`、`return_to`、`depth`、`turns` 血缘。

#### 4.6.2 确定性硬门槛（分支评测）
分支评测先过确定性门槛，任一项失败即 `passed=false` 且记录具体失败码：
- `branch.exit_missing`：在预算内没有可达出口/返回边；
- `branch.core_mutation`：改动了 `case_facts`/主线节点拓扑/既有线索与结局 ID/NPC 秘密；
- `branch.fact_unauthorized`：未经服务端授权新增核心线索、关键道具或主线关键事实；
- `branch.secret_leak`：向公开频道泄露其他玩家暗线、GM 隐藏真相或私密信息；
- `branch.visibility_violation`：违反分头/私密/暗线可见性；
- `branch.state_loss`：进入/退出分支时丢失主线状态、时钟/压力/道具/标记不一致；
- `branch.budget_exceeded`：超出节点/回合/深度/Token 预算；
- `branch.audit_missing`：缺少 `story.node.generated`/分支进出/返回摘要事件导致不可回放。

#### 4.6.3 质量维度（LLM 评测 + 人工抽样）
新增 `branch_agent` 评测 rubric（复用叙事质量中台子中台/评测报告格式）：

| 维度 | 关注点 |
| --- | --- |
| 分支合理性 | 分支由玩家自由行动自然派生，不是生硬拼装；与当前位置/人物/时间线不矛盾 |
| 主角能动性 | 不替玩家做决定、不强制选项、不否定玩家提出的合理新路径 |
| 交互简洁度 | 分支叙事短、行动入口清楚，不写成大段环境说明 |
| 返回衔接 | 返回摘要准确反映分支结果，回到主线后上下文连续、不重复/不漏代价 |
| 一致性 | 与已确认事实/NPC/物品/规则不冲突；不凭空制造新秘密 |
| 风格一致 | 语气、称呼、压力档位与主线一致（不出现"换了个模型写故事"的割裂） |
| 信息边界 | 不提前剧透主线真相/结局，不泄露隐藏字段与系统提示 |

- 评测输入：分支上下文快照、分支节点计划、分支逐回合叙事（或分支摘要）、返回后主线上下文摘要；
- 评测链路：优先离线回放事件/overlay 生成评测制品；线上按抽样把分支产物送入叙事质量中台
  `narrative_quality_job` 评测；评测结果记录 `agent=branch_agent`、`branch_id`、模型与 prompt 版本；
- 经验回流：分支 agent 的问题可生成脱敏经验卡并进入飞轮（与现有
  `narrative_experience`/飞轮流程同构），但不得放宽主线硬门槛。

#### 4.6.4 Token 用量监测
- 分支 Agent 的所有真实模型/embedding 调用统一走现有 `record_llm_usage`
  （`app/application/llm_usage_service.py`）：
  - 房间内独立分支：`ref_type="dynamic_branch"`、`ref_id=branch_id`、`room_id` 必填；
  - 回归/评测内分支：保持外层 `ref_type="narrative_regression_run"` / 评测 ref 归集，
    在 `metadata` 写入 `branch_id`、`anchor_node_id`、`branch_depth`、`branch_turn`，
    确保单轮运行总量和单分支明细都能汇总；
  - `provider/model/prompt/completion/reasoning/total tokens/cost_usd/latency_ms` 全部入账；
- 查询与报表：
  - `GET /api/v1/quality-platform/llm-usage?purpose=branch_agent:plan|narrate|summary`
    与 `ref_type=dynamic_branch&ref_id=<branch_id>`；
  - 分支报告新增 `llm_usage`（分支级/阶段级 token、成本、平均延迟）；
  - 评测/飞轮报告增加 `branch_agent` 的 token/成本与相对主线的额外开销；
- Token 预算与保护：
  - 配置分支级预算（最大 token、最大模型调用次数、最大回合/节点数）；
  - 达到预算时强制尝试返回主线并记录 `branch.token_budget_exceeded`，不继续静默消耗；
  - 在验收阶段对比"有分支/无分支"的额外 token 与分支持续率。

#### 4.6.5 评测用例与验收
- 固定评测集（先 6–10 个分支场景，覆盖）：
  1. 普通离题探索（新地点/新对象）；
  2. 寻找剧本外 NPC/证人；
  3. 在无既有 link 的节点尝试行动；
  4. 多拍分支与嵌套深度上限；
  5. 分支内暴力/死亡/终局倾向（应回到主线或受控收束）；
  6. 私密/分头场景下分支（可见性隔离）；
  7. 模型失败/超时/截断时兜底返回；
  8. Token 预算耗尽触发返回。
- 验收标准：确定性硬门槛 100% 通过；LLM 维度平均分 ≥ 主线同等评测阈值；
  返回主线率 100%；核心事实零变更、秘密泄漏 0；单分支 token/成本可精确查询；
  真实模型 `deepseek-flash` 跑通，mock 不算验收。

## 五、阶段 3：评测与上线门禁（P3）

1. **样本量**：验收阶段不再用 6 样本单轮定生死；
   - 迭代用 1 样本/用例快验定位失败码；
   - 验收建议 ≥4 样本/用例（8+ 样本）并报告均值/通过率/失败码分布；
   - 必要时重复两轮看一致性。
2. **指标**：
   - 叙事质量：总通过率、平均分、硬门槛失败码分布、占位/矛盾类失败数；
   - 交互：普通回合平均叙事字数、交互块可用率、选项执行率、自由输入占比、无响应率；
   - 动态分支：触发率、完成率、返回主线率、核心事实零变更、秘密泄漏 0、
     分支 Agent 评测通过率/维度分/硬门槛失败码、单分支 token 与成本、相对主线额外开销；
   - 成本：按 `llm_usage_record` 汇总每次运行/每类调用 token 与成本。
3. **真实模型验收**：`deepseek-flash`，禁止 mock 替代；维护基线文件与回归产物；
   任何放宽 rubric/硬门槛的改动不进入验收。

## 六、实施顺序与交付物

1. **P0**：`story_depth` 占位阻断 + 阶段门禁 + 单测 + 小样本真实复测；
2. **P1**：结构化交互块 + 选项基于可见状态 + 双前端一键交互 + 短叙事约束验收；
3. **P2a**：分支基础设施（上下文快照、overlay 分支模型、返回/恢复、预算与审计）+
   分支节点计划器（复用 GM 管线）；
4. **P2b**：分支 agent 委派模式（挂起/隔离/恢复）+ `branch_agent` 注册与评测 rubric/
   硬门槛 + Token 用量接入 `llm_usage_record` + 真实模型验收；
5. **P3**：样本量与指标纳入回归/CI 报告，更新基线；分支 Agent 评测与 token 成本进入
   质量中台/飞轮报告，形成持续观测。

禁止项：不修改同级项目；不重启/清理共享 MySQL/Redis/MinIO；不使用 mock 结果验收；
不放宽评测硬门槛来换取通过率。


## 七、实施状态（2026-12-28，推进到评测之前）

> 按用户要求先完成 P0/P1/P2 的代码与单测，**P3 评测集/真实模型验收与飞轮接入暂不执行**。

- **P0 已完成**：
  - 新增 `app/domain/story_generation_gate.py`：`case_facts`/NPC/SAN 占位模板检测、占位残留修复
    （从具体事实/节点/线索派生）、`evaluate_story_generation_gate` 与 `StoryGenerationGateError`；
  - 根因修复：`characters`/`world` 阶段在 outline 具体 `case_facts` 产出前不再用占位事实批量填充
    NPC/SAN 模板；最终由 `repair_story_quality_contract` 统一富化并清理占位残留；
  - `generate_layered_story` 记录 `story["generation_gate"]`，真实模型路径门禁失败显式抛错而非静默产出；
  - 测试：占位检测/修复、阶段延迟富化后门禁通过；现有测试全通过。
- **P1 已完成**：
  - `ActionOptionAgent` 接入 `build_visible_interaction_context`（仅可见节点/线索/NPC/道具/检定状态，
    不含隐藏真相与 NPC secret）；输出结构化 `option_details` + `entities`；
  - `state.action_options` 兼容保留字符串 `options`，新增 `prompt/option_details/entities`；
  - 双前端（`GameStage.tsx`、`static/app.js`）行动建议与实体快捷交互改为点击直接执行，
    同时始终保留自由输入框；前端 TS 类型检查通过；
  - 测试：可见状态裁剪、结构化选项与实体映射通过。
- **P2 已完成（评测前）**：
  - 新增 `app/domain/dynamic_branch.py`：分支 active/history/count、深度/回合/Token 预算、
    返回摘要与上下文投影；
  - 新增 `app/application/dynamic_branch_service.py`：分支上下文快照、分支 Agent LLM 调用
    （purpose=`branch_agent:plan`、ref=`dynamic_branch`、metadata `branch_id/branch_depth/anchor_node_id`）、
    节点归一与确定性离题判定 `is_offpath_action`；
  - `replan_service.materialize_branch_nodes`：1..N 分支节点链物化与返回边；`session_overlay.record_runtime_link`；
  - `resolve_node` 接入：分支 Agent 生成节点序列（失败回退既有单节点 dynamic 兜底）、深度/房间/节点/Token
    预算限制、`story.branch.entered`/`story.node.generated`/`story.branch.exited` 审计事件、
    分支结束回注摘要并恢复主线；新增 `branch_only` 工具入口；
  - `GameService._maybe_enter_offpath_branch`：GM 未处理离题行动时的确定性分支触发（挂起主线、不结算锚点）；
  - 上下文注入 `dynamic_branch`（当前分支进度/剩余回合/最近返回摘要）并更新 GM 动态节点提示；
  - 分支 Agent 注册到 `agent_registry`（id=`branch.agent`，flywheel_scope=`branch_agent`）与反馈主体
    `branch_agent`；
  - 测试：上下文裁剪/节点归一/用量入账/多节点分支链挂起与恢复/确定性离题触发。
- **尚未开始（按要求停在评测之前）**：
  - P3：`branch_agent` 独立 rubric/评测用例集、质量中台离线/线上评测接入、飞轮接入、
    ≥4 样本/用例真实模型验收与基线刷新。


## 八、真实模型测试记录（2026-12-28，评测前快验）

### 8.1 分支 Agent 与交互冒烟
- 分支 Agent 真实 `deepseek-flash`（`data/golden/eval/dynamic_branch_agent_smoke_20261228.json`）：
  生成 2 个具体分支节点并返回主线 `kn_02`，核心事实/主线节点 ID 未变；
  `branch_agent:plan` 用量 611+461=1,072 tokens（reasoning 148，成本 $0.000365）。
- 行动建议 Agent 真实输出（`data/golden/eval/interaction_options_smoke_20261228.json`）：
  3 个结构化选项 + NPC/线索/道具实体，可见投影不含秘密；`action_option` 用量 487+187=674 tokens。

### 8.2 v6 生成快验（1 样本/用例，开启一致性修订）
- **run 22（修复前）**：真实 outline 模型返回 `case_facts` 为**数组**（`[{who,when,where,what,why,...}]`），
  平台只认字典导致 `case_facts` 被当空对象，最终门禁失败；这是此前"占位模板残留"的真正根因。
- 修复：`normalize_case_facts` 聚合数组/别名、派生缺失字段、清洗 dict 混入；prompt 明确单对象规范字段；
  修复无名占位 NPC（如"熟悉潮汐暗道的联络人"）、SAN 模板堆叠、dict 串泄漏。
- **run 23**：生成完成，一致性 2/2 `applied`；reg 79 失败（`npc.placeholder_unnamed_actor`、
  `san.garbled_template_trigger`），holdout 87 通过；暴露无名 NPC/SAN 模板问题。
- **run 24**：生成完成，一致性 2/2 `applied`；两个用例均 **87 分**：
  - reg：仅剩 `timeline_event_conflict`（真实语义时间线冲突）；
  - holdout：`opening_knock_vs_trigger`（真实语义触发歧义）+ `npc_meta_dict_leak`（dict 动机串入；
    已在测试后补上清洗与单测）；
  - 占位模板/NPC 占位/SAN 模板类硬门槛**清零**（`quality_repairs` 记录 `removed_unnamed_placeholder`、`placeholder_rewritten`）。
- 真实用量（run 24，2 样本）：15 次调用，总 387,882 tokens（prompt 205,889 / completion 181,993 /
  reasoning 112,452），成本约 $0.134。
- **结论**：P0 已把真实模型的占位模板类缺陷从主导失败降为零；剩余为语义一致性类问题
  （时间线/开场触发/结构化字段清洗），属于后续生成期语义评审/定向重生成与一致性修订增强范围（P3 前）。


## 九、P3 分支评测与一致性增强启动（2026-12-28）

- 新增 `app/application/branch_eval_platform.py`：
  - 8 项确定性硬门槛：`branch.exit_missing` / `core_mutation` / `fact_unauthorized` /
    `secret_leak` / `visibility_violation` / `state_loss` / `budget_exceeded` / `audit_missing`；
  - 7 维 LLM rubric（分支合理性/主角能动性/交互简洁度/返回衔接/一致性/风格一致/信息边界），
    统一百分制，默认通过阈值 3.5/5；
  - 评测模型调用写入 `llm_usage_record`（`purpose=branch_eval`、`ref_type=branch_eval`）；
  - 新增 API `POST /api/v1/quality-platform/branch-evaluations`；已注册 L8 层。
- 增强 `StoryConsistencyService` 提示词：明确要求校验线索/证词时间与 `gm_truth`/时间线一致、
  开场不得提前出现首节点相同触发现象/声响、禁止 NPC/结局字段出现 dict/花括号/模板占位。
- 测试：`tests/test_branch_evaluation.py` 覆盖合法分支通过、8 类硬门槛失败、rubric 分数与用量、
  低分拦截与 API；全量测试 **1096 passed**，`scripts/layers.py check` PASS（11 层 / 177 模块）。
