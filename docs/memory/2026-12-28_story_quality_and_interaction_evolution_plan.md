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


## 十、P4 新走向完整链路（fork/ending，非独立故事）

> 目标：玩家在游戏中触发新的故事走向时，动态分支 Agent 不只生成可返回的临时侧场景，
> 而是能在**同一故事世界与同一状态**下生成一条完整的新走向链路（新节点、新线索/证物、
> 新 NPC 互动、新结局）；它不是独立的新故事/新房间：沿用原 `case_facts`、世界事实、
> NPC 基础秘密、角色卡、物品、规则与可见性边界，只是主线走向发生分叉/转向。
>
> **明确约束：动态分支 Agent 不取消、不替换。** `return/fork/ending` 是同一个
> `DynamicBranchService`（`branch.agent`）的不同运行模式：`fork`/`ending` 下仍由
> 动态分支 Agent 按走向上下文按需续写后续节点与收束内容，仍使用 `branch_agent:*`
> 的 token 用量账本（新增 `branch_agent:continue` / `branch_agent:ending` 用途）；
> 主线 GM 叙事/工具/状态校验管线继续保留，主线只在走向切换期间挂起/归档而不是换 Agent。

### 10.1 模式定义
- `branch_mode = "return"`（现有）：临时侧场景，必须回到锚点/原目标；
- `branch_mode = "fork"`（新走向，推荐核心形态）：
  - 分支成为新的当前主线走向；原主线未走完的节点不删除，归档为 `archived_path`
    （保留 ID/拓扑/原始事实，供回看与有限回滚）；
  - 新链路可持续生成节点，直到新的收束/结局，不要求回到原主线；
  - 原已结算节点、已获得线索/物品、clock/压力、角色状态全部延续；
- `branch_mode = "ending"`：新走向直接收束为新的 `generated` 结局（走完完整链路后）；
- 独立的 `parallel` 多线并存暂不作为第一版目标。

### 10.2 需要的核心改造
0. **复用同一动态分支 Agent（不是新 Agent）**
   - 继续使用 `app/application/dynamic_branch_service.py:DynamicBranchService` 与
     registry `branch.agent`；只扩展 `plan_branch` 的模式参数（return/fork/ending/continue）
     与上下文快照，不新建第二套 Agent 或旁路 LLM 管线；
   - 动态分支 Agent 负责新走向节点/后续段/结局草案的生成；规则、工具、状态写入与
     一致性校验仍由服务端和现有 GM 管线执行；
   - 用量仍入 `llm_usage_record`：`branch_agent:plan`（初始）、`branch_agent:continue`
     （续写下一段）、`branch_agent:ending`（收束结局）、`branch_agent:summary`（返回摘要）。
1. **分支状态与 overlay**
   - `dynamic_branch` 增加 `mode`、`role="new_mainline"`、`archived_path`、`continuation`；
   - `resolve_node`/`materialize_branch_nodes` 支持不强制返回边（按 mode 校验出口）；
   - 分支节点持续生成：当前预生成 1–3 节点改为“按需继续生成下一段”，避免一次性
     生成整条长链导致截断/成本失控。
2. **受控事实/线索授权（关键）**
   - 现有分支节点强制 `required_facts=[]`/无 `key_items`，只能做空壳过渡；
   - 新走向需允许受控新增**分支配名事实/线索/证物**（带 `origin="branch"`、
     `branch_id`、来源节点、获得条件），由服务端校验写入 overlay；
   - 禁止改动原 `case_facts`、原有 NPC 秘密和原有线索/结局 ID；新增内容必须通过
     一致性检查（不与世界事实/时间线矛盾、不泄露秘密、可见性隔离），并进入评测。
3. **新走向的结局与主线转移**
   - 新链路终点允许生成 `generated` 结局（完整 schema + 条件 + 不可逆确认）；
   - 分叉时把原当前节点之后未走的主线归档，玩家明确进入新走向；可选有限回滚
     （未产生不可逆结果前）或只读回看。
4. **与会话/UI 交互**
   - 玩家触发时明确展示“开启新走向：离开当前主线方向，原线归档”确认；
   - 面板显示当前走向、已生成节点进度、新获得线索/证据、可继续/收束入口；
   - 自由输入始终保留，不把玩家限制在预设选项内。

### 10.3 门禁与评测（按 mode 区分）
- `return` 模式保留 `branch.exit_missing`；
- `fork/ending` 模式改为：
  - `branch.archive_missing`：原主线未走节点未合法归档；
  - `branch.continuation_missing`：既无下一节点也无合法收束/结局；
  - `branch.fact_unauthorized`：新增事实/线索无分支来源授权；
  - `branch.fact_contradiction`：新增事实与世界事实/时间线矛盾；
  - 保留 `core_mutation`、`secret_leak`、`visibility_violation`、`state_loss`、
    `budget_exceeded`、`audit_missing`；
- LLM rubric 增加“新走向延续性、新事实有据、结局可达性、玩家选择尊重”；
- 评测需要覆盖：长期新走向（多轮生成）、新线索/证物可用、新结局收束、原线归档、
  回滚/只读回看、秘密/可见性隔离、Token 预算。

### 10.4 分阶段落地
1. **P4a**：`fork` 状态/归档/不强制返回的主线覆盖与 UI 确认；
2. **P4b**：按需续写新走向节点 + 受控分支事实/线索授权 + 一致性校验；
3. **P4c**：新走向结局生成/收束、回滚/回看与评测门禁；
4. **P4d**：真实模型长链路验收（建议 ≥8 回合/2 条新走向）与基线记录。

### 10.5 P4 落地记录（2026-12-29）
- **P4a**：`dynamic_branch` 状态升级 `dynamic_branch.v2`：`mode=return|fork|ending`、`role=new_mainline`、
  `archived_path`（原主线未走节点归档，不删除/不改正史）、`pre_fork_state`、`continuations`、
  `branch_facts`、`ending_id`；`materialize_branch_nodes` 按 mode 决定是否强制返回；新增
  `POST /api/v1/rooms/{id}/branches/fork|rollback` 与 `end`，双前端新增新走向面板与开启确认
  （离开当前主线方向、原线归档），自由输入保留；房间视图 `state.dynamic_branch` 投影为
  `branch_view_payload`（隐藏归档内容与未发现事实全文）。
- **P4b**：同一 `DynamicBranchService`（`branch.agent`）扩展 `branch_mode=continue/ending`：
  `branch_agent:plan/continue/ending` 分用途入账；新走向节点结算时按需续写下一段（配置
  `story_dynamic_branch_fork_max_nodes/max_turns/token_budget/step_nodes`）；分支 Agent 可提议
  `new_clues`（clue/fact/evidence），服务端 `authorize_branch_facts` 强制 `origin=branch`、
  `branch_id`、`source_node_id`，拦截秘密长片段重合、直接否定核心事实与重复文本，写入
  `session_overlay` 并接入既有线索揭示；禁止改写 `case_facts`/既有线索/结局/NPC 秘密。
- **P4c**：新走向可经 `POST /branches/end` 或续写返回 `ending` 收束为新的 `generated` 结局
  （`ending_branch__<branch_id>`，不走原预设结局）；未获得分支线索/未收束前 `rollback` 恢复
  `pre_fork_state` 并清理 overlay 分支节点/线索，历史保留只读归档；评测平台升级
  `branch_evaluation.v2`：fork/ending 启用 `archive_missing`/`continuation_missing`/
  `fact_contradiction`，受控分支事实允许通过授权检查，rubric 增加新走向延续性/新事实有据/
  结局可达性（`branch_rubric.v2`）。
- **P4d**：真实模型 `deepseek-flash` 验收 `scripts/fork_branch_acceptance.py` →
  `data/golden/eval/fork_branch_acceptance_20261229.json` passed=true：2 房间、3 条新走向
  （含 1 次真实回滚）、8 个真实行动回合、2 个新结局（「潮满时封口：灯油暗道与守塔人的归处」
  「潮水合上的编号」），按需续写与受控分支事实/线索授权生效，原 `case_facts` 与正史线索未改写，
  评测硬门槛与事件审计通过，用量分用途入账。全量测试 **1107 passed**；`scripts/layers.py check` PASS；
  双前端构建通过。


## 十一、故事链路层（StoryChain）目标设计（2026-12-29 需求确认）

> 目标：把“故事链路”提升为独立层次。生成式故事（非预设）开局完成一条基线链路；
> 运行期主持 Agent 根据玩家交互判定是否触发新的故事链路事件；触发后由新的故事链路
> Agent 在同一故事世界与状态下生成新的链路；新链可以迭代与嵌套；同时保留轻量的临时
> 链路生成，避免每次交互都触发重链路生成。

### 11.1 需求确认（用户口径）
- **基线链路**：建房时由故事 Agent 按标签与房主意图生成 draft，开局后依据玩法模式是否
  接受玩家角色钩子完成正式故事（现有 draft→final 分段与蓝图阶段仍作为基线保留）；
  完成后视为完成一次故事链路，登记为根链基线。
- **新链不分段**：运行期新故事链路生成**不做分段式流水线**（不重复
  theme/world/characters/outline/scene_cards/prose）；新链 Agent 直接根据必要信息
  生成后续链路（链节点、受控事实/线索/证物、结局等），一次生成或按需直接续写。
- **模式决定角色信息可见性，且全程一致**：玩法模式（调查 / 饰演）直接决定 LLM 对
  角色信息的可见性。调查模式或注入策略为不可见时，角色背景、角色钩子（重要之人/
  意义深长之地/珍贵之物/关键连接）、暗线等对**所有 LLM 调用全程不可见**（基线生成、
  筹备、主持 GM、临时分支/新链 Agent、行动建议、评测审查等都不注入、不序列化）；
  饰演模式按解析后的注入策略可见。角色不可见不等于角色卡数值不可用。
- **临时链路**：保留轻量临时链路生成（现有 return 临时分支 / 单占位链）承接即时回合，
  只在主持 Agent 判定触发且满足条件时升级为持久新链；支持迭代与嵌套（链树）。

### 11.2 目标链模型
- `StoryChain`：`chain_id`、`parent_chain_id`、`root_chain_id`、`depth`、`mode`
  （`baseline`/`temp`/`persistent`）、`play_mode`、`role_visibility_policy`、`scope`、
  `status`（active/generating/archived/ended/rolled_back/failed）、链摘要、链节点、
  受控事实/线索/证据、结局、归档路径、预算、用量、`quality_report`。
- 基线链路登记为根链（`baseline`，含 draft/final 与 `blueprint`/`run_sheet` 引用）；
  运行期新链写入链树并保留父链/兄弟链只读回看；子链不得覆盖父链正史与既有 ID。
- 兼容现有 P4 `dynamic_branch`：`return` 作为临时链/临时分支，`fork`/`ending` 映射为
  持久新链模式；状态投影与 API 保持兼容。

### 11.3 主持 Agent 触发与链路 Agent
- 主持 Agent 在正常叙事/工具流程中获得“是否触发故事链路事件”的判定入口（工具或
  结构化事件），输出触发原因、证据（玩家行动/状态变化）、范围（临时/持久）、父链、
  建议方向；服务端校验预算、冷却、去重与是否可升级持久链。
- 触发临时链路走轻量生成，不升级重链 Agent；满足升级条件并确认时再创建持久新链。
- 新链 Agent 直接生成链级结果（非分段）：按必要信息输出节点链、受控事实/线索/证物、
  收束/结局草案与受控变更；规则、工具、状态写入与一致性校验仍由服务端与主线 GM 管线执行。
- 可迭代/嵌套：链携带 `parent_chain_id` 与深度，受嵌套深度/链数/节点/回合/Token 预算限制；
  回滚、归档、收束按链树处理并保留审计。

### 11.4 新链 Agent 上下文（必要信息、按可见性投影）
- 世界正史：前提、主题、`world_facts`、`timeline_anchors`、`gm_truth`、`case_facts`、
  既有结局/线索定义（GM 侧，禁止泄漏到玩家文本）。
- 当前状态：当前节点、已结算节点、已发现线索、已获得物品、`clock/flags`/压力/状态、
  活跃链树、父链/兄弟链摘要与归档标题、当前预算。
- 触发信息：触发原因、玩家原话与证据、范围、父链、深度、禁止修改的 ID。
- 角色信息：仅当 `play_mode`/注入策略允许时注入角色卡公开信息、角色钩子与暗线；
  调查模式或不可见策略下**完全不注入**（与基线生成/主持 GM 同一投影，全程不可见）。
- 质量经验：active 质量经验约束、上次失败码。
- 明确排除：其他玩家暗线、单独场景私有内容、系统提示、内部 ID/调试字段。

### 11.5 一致性检查与质量审查沿用
- 结构/引用：schema、唯一链前缀 ID、节点链与结局可达、预算与审计事件。
- 核心事实不可变：不得修改 `case_facts`、原线索/结局、NPC 秘密；新增事实/线索/证物必须
  带 `origin=chain`、`chain_id`、`parent_chain_id`、`source_node_id` 与发现条件。
- 世界与时间线：与 `world_facts`、时间线、世界时钟、NPC 知识边界一致；保留已得线索/
  物品/节点；子链不能覆盖父链/兄弟链。
- 可见性：统一角色信息投影（调查模式/隐藏策略全程不注入任何 LLM 上下文）；单独场景与
  私密内容按查看者裁剪；秘密长片段检查 + LLM 审查双保险。
- 质量审查复用：新链输出走与基线一致的质量审查（结构门禁、适配后的生成门禁、一致性
  审查与最小修复重试、`branch_eval` 硬门槛与 rubric、`narrative_eval` 预检），失败
  阻断激活并显式记录；不静默回退 mock；质量报告入链与质量中台/飞轮。

### 11.6 异步处理
- 主持触发后立即返回当前回合，用临时链/占位承接；服务端创建链生成任务（复用任务
  outbox/Worker 模式）并写 `story.chain.triggered` 事件。
- Worker 在事务外生成 → 质量审查/修复 → 两阶段提交（房间锁/租约 + 提交前复核状态）；
  期间状态为 `generating`，前端显示 pending，完成后发 `story.chain.ready/failed`。
- 幂等键（房间、触发回合、父链、范围、动作摘要），支持取消/替换、超时、预算预留与
  失败显式记录；用量按 `chain_agent:*` / `story_chain` 记账。

### 11.7 当前差距（对照 11.1–11.6）
- 已有：基线 draft→final 分段生成、蓝图阶段流水线、生成门禁/审阅/一致性/开局预检；
  P4 单链 `dynamic_branch`（return/fork/ending）状态、按需续写、受控事实授权、归档、
  回滚、收束、手动 `branch_eval_platform` 评测与用量账本。
- 缺少：① `StoryChain` 实体与链树（嵌套/迭代/父链/临时链与持久链区分、基线登记为根链）；
  ② 主持 Agent 独立触发判定与触发事件/冷却去重/升级策略；③ 新链 Agent 直接链级生成与
  完整必要上下文（含按模式可见性投影）；④ 全链异步任务、pending/临时占位、幂等与两阶段提交；
  ⑤ 新链自动沿用生成门禁/一致性审查/评测 rubric 与质量报告；⑥ 角色信息在调查模式/隐藏
  策略下对所有 LLM（含新链/临时链）的全链路不可见统一约束与测试矩阵。

### 11.8 建议落地顺序
1. `StoryChain` 领域模型与链树（基线登记为根链；兼容现有 `dynamic_branch`）；
2. 角色信息统一可见性投影（`play_mode` + `story_injection`）与全链路测试矩阵；
3. 主持 Agent 触发判定/事件 + 临时链与持久链升级策略；
4. 新链 Agent 直接链级生成（不分段）+ 必要上下文 + 服务端一致性与质量审查复用；
5. 异步链任务/Worker + pending/占位 + 幂等/取消/回滚/嵌套；
6. 评测、用量账本、飞轮接入与真实模型验收（含调查/饰演模式矩阵）。

### 11.9 StoryChain 首版落地记录（2026-12-29）
- **链层实体**：新增 `app/domain/story_chain.py`（`story_chain.v1`，状态存 `state.story_chains`）：
  根链基线 `chain_root`（开局 finalize 登记，记录 `play_mode`、`role_visibility_policy`、
  节点/结局引用与质量报告）、持久子链/临时链、`parent_chain_id/root_chain_id/depth`、
  `trigger`、`archived_path`、`quality_report`、链树与上下文/前端视图投影；子链继承父链
  玩法模式与可见性策略，不能在链路中途扩大角色信息可见性。
- **玩法模式统一可见性**：`play_mode.py` 新增 `character_visibility_policy/character_for_llm/
  character_hidden_terms`；`ContextService.character_for_story_context` 按模式强制投影
  （调查模式即使旧 `story_injection=story_agent` 也隐藏背景/钩子/暗线）；分支/新链上下文
  快照新增 `play_mode`、`play_mode_guidance`、`character_info`（仅饰演且可见策略下注入，
  调查模式不读取、不序列化）与 `story_chain` 链树上下文；新链提示词明确“直接根据必要信息
  生成后续链路、不分段”，并禁止引用/推测不可见角色信息。
- **主持触发 + 异步**：新增通用工具 `propose_story_chain`（CoC / DnD / 自定义三规则集）
  与 `_handle_propose_story_chain`：校验模式/预算/嵌套深度后创建 `generating` 链记录、
  入队 `AgentJob(kind=story_chain_generate)` 并立即返回 `queued`，当前回合不阻塞；
  `AgentJobWorker` 新增 dispatch → `story_chain_job_service.process_story_chain_job`
  → `GameService.generate_story_chain_job` 后台生成并激活链，写
  `story.chain.triggered/ready/failed`；失败显式标记 `failed` 不静默回退 mock。
- **迭代与嵌套**：允许在新走向节点上再次开启子链：父分支挂起
  （`dynamic_branch.suspended`）、父链状态 `suspended`，子链 `depth+1`；回滚子链恢复父分支、
  父节点与父链 `active`；支持链深度/数量配置 `story_chain_max_depth=4`、
  `story_chain_max_chains=24`。
- **质量审查复用**：新增 `app/application/story_chain_quality_service.py`：
  生成候选写入前检查占位模板/模板字段泄漏/秘密长片段/不可见角色信息泄漏/节点与结局必填
  （失败写 `story.chain.quality_failed` 并拒绝写入）；收束后复用
  `branch_eval_platform` 硬门槛 + rubric 与占位/泄密检查生成链级 `quality_report`
  （`passed/hard_gate_failed/llm/rubric_version`），写入链记录并审计。
- **前置/文档**：平台层 L4 注册新模块并 `scripts/layers.py render/check` PASS；
  三规则集工具清单测试更新；旧前端与 React 新走向面板显示异步生成中提示。
- **测试**：新增 `tests/test_story_chain.py` 8 项（链树继承/深度上限、模式可见性与主持上下文、
  占位与隐藏角色泄漏阻断、基线根链登记与视图、fork 链生命周期/嵌套回滚/质量报告、
  占位候选阻断事件、主持触发异步入队+Worker 激活、失败显式标记）；全量测试 **1115 passed**，
  `scripts/layers.py check` PASS（11 层 / 180 模块），双前端构建与 `tsc` 通过。
- **真实模型验收**：`scripts/story_chain_acceptance.py` → `data/golden/eval/
  story_chain_acceptance_20261229.json` passed=true（`deepseek-flash`）：
  调查房间基线根链 `hidden` 且角色钩子未进入故事；饰演房间主持触发入队后 Worker 真实生成
  新链「分岔：旧码头的灯油味」（根链子链 depth=1、3 节点、3 条受控事实、质量通过），
  2 回合真实行动可继续叙事；嵌套子链 depth=2 创建后回滚恢复父链 `active`；收束为新结局
  「终局：潮满封渠，灯油账冷」且链级质量报告通过；`case_facts` 与正史线索数量未变。

### 11.10 故事链路并入测试/质量中台（2026-12-29）
- 子中台注册：`narrative_quality_platform` 新增 `story_chain_evaluation`（故事链路测评中台），
  API 前缀 `/api/v1/quality-platform/story-chain-evaluations`，能力含占位/泄密/不可见角色检查、
  `branch_eval` 双门禁、rubric v2、房间链评测与评测持久化；`/quality-platform/subplatforms`
  与 `/quality-platform/summary` 均包含。
- 数据与模型：新增 `StoryChainEvaluation` 模型与迁移 `0037_story_chain_evaluation`
  （room_id/chain_id/parent_chain_id/depth/mode/play_mode/role_visibility_policy/passed/
  score/hard_gate_failed_json/report_json/source/model/created_at）。
- 接口：`POST /quality-platform/story-chain-evaluations`（按 bundle 评测并入库）、
  `GET /quality-platform/story-chain-evaluations`（汇总+列表过滤）、
  `GET /quality-platform/story-chain-evaluations/{id}`、
  `POST /quality-platform/story-chain-evaluations/rooms/{id}`（对实际房间基线根链或
  运行期新链构建评测包并入库）。
- 自动入库：开局基线根链质量报告与运行期新链收束质量报告在运行时写入同一中台表；
  `story_chain_eval_platform.summary()` 提供总数/通过率/分数/按模式与玩法分布/硬门槛失败计数；
  质量中台页面 `/quality-platform` 新增“故事链路测评中台”汇总与记录表。
- 测试：`tests/test_story_chain.py` 增加 API、子中台注册、summary、房间基线评测与
  运行期评测断言（共 9 项）；`tests/test_narrative_quality_platform.py` 子中台清单同步。

### 11.11 新故事链路生成开关（2026-12-29）
- 房间设置新增 `story_chain_enabled`：预设故事默认关闭，生成式故事默认开启；
  房主可在房间设置（旧前端设置弹窗与 React 房间设置卡）显式开关，接口
  `GET/PUT /api/v1/rooms/{id}/settings` 返回与保存该项。
- 默认解析与读取：`app/domain/story_chain.py` 的 `default_story_chain_enabled`
  与 `story_chain_enabled`（显式设置优先，未设置按 `story_source` 判定）。
- 拦截点：`POST /branches/fork`、主持工具 `propose_story_chain`、异步任务
  `generate_story_chain_job` 与新链物化创建新主线链时均检查开关；关闭时返回/
  记录明确错误（`STORY_CHAIN_DISABLED` 或工具错误），不创建新链；已存在的活动链仍可
  收束或回滚；`return` 临时分支不受影响。
- 关联行为：生成式故事开局登记基线根链需开关开启；生成式房间开局前关闭开关则
  不登记根链、不写入基线评测；修复开局 finalize 未保留房间 `settings` 的问题。
- 上下文与前端：`world.story_chain.enabled`、分支快照与房间视图 `state.story_chain_enabled`
  下发；双前端在关闭时禁用“开启新走向”并提示可在房间设置开启；GM 提示仅当
  `world.story_chain.enabled` 为 true 才使用 `propose_story_chain`。
- 测试：`tests/test_story_chain.py` 增加开关默认值、设置读写、关闭拦截触发/开启、
  重新开启可用、预设默认关闭、开局关闭不登记根链等断言（共 10 项）；同步视图计算字段
  的只读回归断言。

### 11.12 测评闭环推进（2026-12-29）
- **在线覆盖**：分支评测 API 未显式传 `use_llm` 时，在真实模型可用下默认启用 rubric
  （`branch_eval_llm_default_enabled=true`）；运行期新增评测入库路径：
  - 新链候选未过质量审查 → `source=runtime_generation`（passed=false，失败码）；
  - 新链回滚 → `source=runtime_rollback`（校验无已发现分支事实、清理 overlay、
    嵌套恢复父链，记录 `rollback_checks`）；
  - 异步链任务失败 → `source=runtime_failed`（`story_chain.generation_failed`）；
  - `branch_eval` 对 `rolled_back`/`failed` 中止链不强制收束结局与当前节点检查，其余
    核心事实/授权/泄密/归档等硬门槛继续生效。
- **飞轮汇总与发布门禁**：`flywheel_service.story_chain_quality_metrics()` 汇总
  `story_chain_evaluation`（样本/通过率/平均分/按模式与玩法分布/硬门槛失败计数）与
  `branch_agent:*`/`branch_eval` 用量（records/tokens/cost）；写入 `summary` 与
  `report_markdown` 新增“故事链路与分支评测（测试中台）”章节；`flywheel_ci.py`
  在评测样本达到 `flywheel_story_chain_min_samples=5` 且通过率低于
  `flywheel_story_chain_min_pass_rate=0.8` 时将 `story_chain_quality` 纳入失败门禁。
- **经验闭环自动化（候选层）**：新增故事链路/分支失败码到通用脱敏经验模板的数据映射；
  `story_chain_eval_platform.record_evaluation` 对失败评测自动创建或累加 `candidate`
  经验卡（source=`story_chain_eval`，按维度/模式/约束指纹去重），仍保留人工/回归
  rollout 后才可 active。
- 测试：`tests/test_story_chain.py` 覆盖回滚/失败/生成失败评测入库、飞轮指标与报告章节、
  CI 阈值门禁、失败评测自动生成候选经验卡（共 12 项）。

### 11.13 测评闭环第二轮推进（2026-12-29）
- **其他测评实时化**：`OtherEvaluationPlatform` 优先读取实时数据并标注 live 来源：
  KP(AI) 桌聊从 `room.chat`（ooc/target=kp）事件统计查询/回复/守卫/状态改动与延迟；
  A2A 从 `a2a.*` 事件用 `A2AMetricsService` 汇总成功率/反馈；角色 Agent 从
  `CharacterAgentTrace` 统计 ready/fallback/延迟/用量；道具 Agent 合并 `llm_usage_record`
  `purpose=item_agent` 实时调用量；无实时数据仍回退既有验收产物，不伪造通过。
- **经验自动验证与 A/B**：失败评测自动沉淀的候选经验卡出现次数达到
  `experience_auto_validate_min_occurrences=3` 自动 candidate → validated；
  新增 `POST /quality-platform/experiences/auto-promote` 批量推进；
  新增 `quality_experiment_service`（稳定哈希分桶 `GET /quality-platform/experiments/assignment`
  与两版本评测对比 `POST /quality-platform/experiments/ab-compare`，复用评测集合回归决策）。
- **非叙事维度**：新增 `non_narrative_eval_platform` 与
  `GET /quality-platform/non-narrative-evaluations`（并汇总入 `/quality-platform/summary`）：
  规则正确性（规则集/工具数与规则验收产物）、多人协作（房间/成员/KP 桌聊状态隔离/A2A）、
  UI E2E（最新 E2E/玩法验收产物）、性能（LLM 与交互延迟 p50/p95、token 与成本，p95
  超过 `non_narrative_p95_latency_warn_ms` 告警）；质量中台页面新增非叙事维度区块与
  “自动验证高频候选”按钮。
- **运行时 rubric**：`story_chain_quality_llm_enabled` 默认改为开启（真实模型可用时新链收束
  自动跑 rubric，可显式关闭）；测试用 fake branch 场景通过 fixture 关闭以保持确定性。
- 测试：`tests/test_story_chain.py` 共 14 项覆盖实时其他测评、非叙事接口、候选经验自动验证、
  自动验证 API 与 A/B 分桶/比较。

### 11.14 测评闭环第三轮推进（2026-12-29）
- **KP 辅助实时化**：`OtherEvaluationPlatform` 的 `kp_assist` 优先从 `gm.assist` 事件与
  `interaction_event`（gm_assist / gm_narration+assist_seq）实时统计查询量、模型成功率、
  回退数、采纳率、延迟与 token；无实时样本回退验收产物。
- **UI E2E 自动运行**：新增 `ui_e2e_service.run_ui_e2e` 与
  `POST /quality-platform/e2e/run`（默认 mock、独立临时库运行 `scripts/e2e_modes.py`，
  可指定 scenario/timeout），结果写入 `data/e2e/modes_*.json` 并由非叙事测试中台读取。
- **自动调优与经验激活**：
  - 新增 `quality_tuning_service`：`analyze()` 输出经验/提示词/平台维度调优建议
    （含故事链路失败码对应提示词约束、叙事质量低通过率复核、非叙事告警排查）；
    `apply_safe()` 执行安全生命周期动作：高频 candidate→validated、正归因 validated→active、
    负归因 active→retired；不自动改代码提示词或模型（明确返回 not_applied）；
  - 新增 `POST /quality-platform/tuning/analyze`、`POST /quality-platform/tuning/apply`；
  - 中台页面新增“运行 UI E2E（mock）/调优分析/应用安全调优”按钮。
- 测试：`tests/test_story_chain.py` 增加 KP 辅助 live 指标、UI E2E runner（fake subprocess）、
  自动调优分析与安全应用（正/负归因经验流转）覆盖（共 15 项）。

### 11.15 测评闭环第四轮推进（2026-12-29）
- **真实浏览器 UI 冒烟**：新增 `scripts/ui_browser_smoke.cjs`（playwright-core + 本地
  Chromium）检查首页渲染、质量中台关键区块、移动端无横向溢出与交互按钮；
  `ui_e2e_service.run_browser_smoke` 与 `POST /quality-platform/e2e/browser-smoke`
  可一键运行并写入 `data/golden/eval/ui_browser_smoke*.json`；非叙事测试中台自动读取。
  本机实测 passed=true（Portal 首页 + 模式服务中台页 + 390px 布局）。
- **周期任务与 CI**：新增 `scripts/quality_cycle.py`（调优分析/可选安全应用、非叙事汇总、
  可选 mock E2E 与浏览器冒烟、`--strict` 门禁）；`.github/workflows/ci.yml` 增加
  “Quality platform cycle” 步骤与定时任务下的 mock E2E 步骤；中台页面新增“浏览器 UI 冒烟”
  按钮。
- **自动调优说明**：激活经验卡会自动进入故事生成 active 经验上下文（经验→提示词约束
  的自动调优链路已存在）；代码级提示词/模型替换仍保持人工评审边界。
- 测试：`tests/test_story_chain.py` 增加浏览器冒烟 runner（fake）、非叙事读取浏览器产物、
  quality_cycle 报告与 CI workflow 断言（共 16 项）。

### 11.16 测评闭环第五轮（2026-12-29）
- **浏览器全流程冒烟**：`scripts/ui_browser_smoke.cjs` 扩展为完整交互流程：
  demo 登录 → 自定义模式 → 创建生成式房间（选标签/填标题）→ 打开房间设置 →
  校验“开启新故事链路”默认勾选并可保存切换（`UI_SMOKE_FULL=0` 可回退轻量模式）；
  本机真实 Chromium 实测 passed=true（含 full_room_flow 步骤）。
- **CI 定时浏览器冒烟**：`.github/workflows/ci.yml` 定时任务在本地 Chromium/Node 可用时
  运行 `quality_cycle.py --run-browser-smoke`，不可用则显式跳过，不伪造通过。

### 11.17 安装浏览器自动化依赖并接入 CI 全量运行（2026-12-29）
- 根 `package.json` 增加开发依赖 `playwright-core@^1.65.0`；执行
  `npx playwright-core install chromium` 安装对应 Chromium（本地缓存 chromium-1254）。
- `scripts/ui_browser_smoke.cjs` 改为优先使用 `chromium.executablePath()`，并回退扫描
  本地 ms-playwright 缓存，不再硬编码浏览器版本路径。
- `.github/workflows/ci.yml` 增加 Node 22、`playwright-core@1.65.0` 与
  `playwright-core install --with-deps chromium` 安装步骤；每次 CI 自动启动单进程
  uvicorn 应用后运行完整浏览器冒烟（demo 登录→建房→房间设置开关→中台页面），并在
  always() 步骤停止该进程；定时任务保留 mock API E2E。
- 本机已安装并复测：完整浏览器冒烟 passed=true。

### 11.18 P0 推进（2026-12-29）
- **A/B 接入运行时**：`quality_experiment_service.assignment_for_room` 支持全局配置
  `quality_ab_experiment_id` 与房间 settings 覆盖；房间开局按稳定哈希分桶 A/B 并写入
  `state.quality_experiment`（事件 `quality.experiment.assigned`）；B 组约束进入
  `StoryGeneratorService.generate_layered_story` 的质量经验上下文与动态分支/新链 Agent
  提示词；主持上下文 `world.quality_experiment` 下发；房间视图只暴露 experiment_id/variant，
  不暴露内部约束文本；质量报告（基线/收束/预校验）与 `story_chain_evaluation` 记录
  experiment 并在 summary 增加 `by_experiment`。
- **新链收束前硬门禁**：`_handle_resolve_node` 在结局落库前调用
  `_prevalidate_new_mainline_ending`（确定性硬门槛预校验 + branch_eval/占位/泄密/模式检查），
  失败写 `story.chain.quality_failed(stage=pre_ending)`、写评测 source=`runtime_precheck`
  并明确拒绝（`BRANCH_ENDING_FAILED`），房间保持进行中可重试；失败事件/评测在事务外抛出
  以保证落库。
- **异步链任务治理**：新增
  - 取消/替换：新 `propose_story_chain` 自动取消同房间旧的 generating 链与 pending/processing
    任务（`story.chain.cancelled`），新增
    `POST /api/v1/rooms/{id}/branches/pending/cancel`；
  - 超时：`story_chain_job_timeout_seconds=600`，超时链显式 failed 并写事件；
  - 重试上限：`story_chain_job_max_attempts=2`（`_attempt` 透传），未达上限重试，达到上限
    明确失败并返回；成功/失败清理预算预留；
  - 预算预留：入队时链 `budget.reserved_tokens=2000`（`story_chain_job_token_reserve`）。
- **真实模型复测**：在 rubric 默认开启后重新运行 `scripts/story_chain_acceptance.py`
  （deepseek-flash）passed=true：新链「码头：退潮后的灯油味」、结局「油迹干后的码头」，
  链级质量报告通过（`branch_rubric.v2`，`branch_eval` 真实调用 1 次），
  `data/golden/eval/story_chain_acceptance_20261229.json` 已刷新。
- 测试：`tests/test_story_chain.py` 增补 A/B 运行时分配与约束注入、收束前门禁阻断与
  precheck 评测入库、异步取消/替换/跳过/超时（共 19 项）。

### 11.19 测试标准 v1 落地（2026-12-29）
- **测试隔离**：`tests/conftest.py` 默认关闭异步标题 Agent 环境变量
  `TITLE_AGENT_LLM_ENABLED=false`，并增加 autouse 清理 `story_chain_evaluation`，
  避免测试中台表跨用例污染飞轮 CI；标题 Agent 专项用例仍可显式 monkeypatch 开启。
- **rubric 失败关闭**：
  - 叙事评测 `narrative_quality_pass_score=60`（配置化），显式/自动请求 rubric 但调用失败
    时 `passed=false`，报告新增 `rubric_required/rubric_failed_closed/pass_threshold`；
  - 分支/故事链路 `branch_eval_pass_average=3.5`（即 70 分，配置化），请求 rubric 但失败时
    `passed=false`，报告新增 `pass_average/pass_score/llm.required/llm.failed_closed`；
    故事链路质量报告透传门禁字段。
- **飞轮口径与基线门禁**：
  - `story_chain_eval_platform.summary(window_days)` 增加 `by_stage`/`by_experiment`/
    `release_*`（仅 `stage=completion` 计入发布通过率）；飞轮默认 30 天窗口，CI 门禁使用
    `release_evaluations` 与 `release_pass_rate`；
  - `flywheel_ci.evaluate_baseline` 增加基线过期检查（默认 60 天，过期判 fail）、
    样本数告警（默认低于 4 条写入 warnings）与 `baseline_age_days/sample_count/warnings`。
- **统计规则**：经验归因需最近至少 2 条记录且平均贡献绝对值 ≥0.25 才自动激活/退役
  （配置 `experience_attribution_min_samples/min_abs_contribution`）；A/B 每组至少
  4 个样本才给出 winner，否则 `winner=insufficient_data`（配置 `quality_ab_min_samples_per_variant`）。
- **CI 前端构建**：`.github/workflows/ci.yml` 增加旧前端 `npm ci && npm run build` 与
  React 前端 `npm ci && npm run build`（含 `tsc --noEmit`）。
- 测试：新增 rubric 失败关闭、通过阈值元数据、基线过期/样本告警、A/B 样本不足、
  归因最小样本与飞轮隔离断言；全量测试 **1126 passed**。

### 11.20 测试标准落地：全量切换到 MySQL 测试库（2026-12-29）
- **禁止 SQLite 测试回退**：`tests/conftest.py` 强制从环境或 `.env` 读取
  `MYSQL_TEST_URL`（必须 `mysql...`），将其同时设为 `DATABASE_URL`，未配置直接报错；
  本地 `.env` 指向专用 `trpg_test` 库。
- **测试隔离**：会话开始时重建 `trpg_test` 测试库结构（Alembic 迁移到 head）；
  每个用例前清空全部业务表，仅保留迁移种子表 `ruleset`/`ruleset_version`；
  `story_chain_evaluation` 等中台表不再跨用例污染。
- **MySQL 兼容修复**：
  - 新迁移 `0038_widen_identity_fields`：`profile.slot`→64、`profile.family`→32、
    `character.status`→32、`item_instance.visibility`→64（MySQL 严格模式不再因
    `permanent_madness`、`scene:solo:...`、测试自定义档案 slot 报 Data too long）；
  - `prune_owned_rooms` 只查询 `Room.id` 排序再删除，避免大 JSON 行触发
    MySQL `Out of sort memory`；
  - `AgentJob` / `NarrativeQualityJob` 入队时间截断到秒，避免 MySQL DATETIME(0)
    进位导致 `available_at` 落在未来而任务不被认领；
  - 测试自包含化：叙事质量摘要/校准导出/活跃经验上下文测试自行创建所需数据；
    反馈聚合按 id 排序；重试测试显式回拨 `available_at`。
- **CI**：`.github/workflows/ci.yml` 增加 MySQL 8 service（库 `trpg_test`）、
  `MYSQL_TEST_URL`/`DATABASE_URL` 环境变量；测试与浏览器冒烟服务均使用 MySQL。
- **验证**：全量测试在 MySQL `trpg_test` 上 **1127 passed**（308.9s），无 SQLite 测试回退；
  本机 dev_up 服务同样连接 MySQL 业务库。

### 11.21 反馈→候选经验卡自动闭环（2026-12-29）
- **结构化负反馈自动沉淀**：新增 `app/domain/feedback_experience.py` 规则表
  （玩家 9 个反馈维度→叙事维度；Agent 8 个差评原因标签→叙事维度）与
  `app/application/feedback_experience_service.py`：
  - `submit_feedback` 低分（默认 ≤2，配置 `feedback_experience_low_score`）自动生成
    candidate 经验卡，只使用维度评分，不读取评论原文；
  - `submit_agent_feedback` 差评（rating=down）按原因标签生成 candidate，未映射标签忽略；
  - 同一维度/模板/约束指纹幂等聚合 occurrences，达到阈值 3 自动 candidate→validated，
    active 仍需归因回归/人工 rollout；不自动激活，不把故事专名/秘密写入经验卡；
  - 反馈 API 响应增加 `experience_candidates`（id/维度/模板/状态/出现次数/是否新建），
    反馈写入失败不受经验卡异常影响（显式 best-effort）；新增配置
    `feedback_experience_candidate_enabled` 可关闭。
- **可观测**：质量中台经验卡表格显示来源（feedback / agent_feedback / story_chain_eval）；
  `quality_tuning_service` 候选验证建议标注来源。
- 测试：新增 `tests/test_feedback_experience.py`（4 项：低分脱敏候选、阈值自动验证、
  Agent 差评标签去重与同消息不重复累计、规则维度校验与开关关闭），
  相关 `test_analytics`、`test_agent_message_feedback` 均通过；
  全量测试 **1130 passed**（MySQL，437.6s），分层检查 PASS（11 层 / 187 模块）。

### 11.22 道具 Agent 在线质量评测（2026-12-29）
- **在线质量指标**：`other_eval_platform._item_agent` 新增 `_live_item_quality`，
  从运行期 `a2a.responded(task=story.item.create, to_agent=item)` 事件与
  `item_instance` 计算：调用/成功/拒绝/可重试/失败、validator 失败、降级调用与降级率、
  p95 延迟；道具硬门槛覆盖关键道具未绑定节点/线索、关键道具携带 effects、
  关键道具 visibility 非 public、普通道具 uses_remaining 非正、空名称/描述、
  同房间重名。低于阈值/存在硬门槛失败时标记 `attention`，否则 `pass`。
- **配置化阈值**：`item_live_min_success_rate=0.9`、`item_live_max_fallback_rate=0.5`。
- **离线+在线联合**：存在黄金集产物时保留 `golden_*`，同时附带 `live` 与 `live_usage`；
  离线全过但在线降级/硬门槛告警时整体判 `attention`；无产物时直接返回在线质量指标。
- **调优联动**：`quality_tuning_service.analyze` 汇总其他测评 attention 并生成
  `other_eval_attention:<id>` 排查建议；evidence 增加 `other_eval_attention`。
- 测试：新增 `tests/test_item_live_eval.py` 3 项（干净在线通过、硬门槛/降级/重名告警与
  调优建议、离线黄金集+在线告警联合判定）；全量测试 **1133 passed**（MySQL，456.5s），
  分层检查 PASS（11 层 / 187 模块）。

### 11.23 历史反馈幂等回填（2026-12-29）
- `feedback_experience_service.backfill_existing_feedback(dry_run=False)`：
  - 扫描历史 `Feedback` 表：玩家低分维度反馈与 message 差评原因标签（`agent:` 前缀）转经验卡；
  - 使用同模板历史反馈计数与已有 `occurrences` 的较大值回填，重复执行不累加（幂等）；
  - 达到阈值自动 candidate→validated，新卡记录 `source=feedback/agent_feedback`；
  - `dry_run=true` 只返回计划不写库；配置关闭时明确 skipped；
  - 不复制评论原文/消息正文，保持脱敏。
- API `POST /api/v1/quality-platform/experiences/backfill-feedback`（支持 `dry_run`）；
  质量中台经验卡区新增「回填历史反馈」按钮；新增 CLI
  `scripts/backfill_feedback_experiences.py [--dry-run]`。
- 测试：`tests/test_feedback_experience.py` 增加历史反馈 dry-run、阈值验证、重名去重与
  二次执行幂等断言（共 5 项）；全量测试 **1134 passed**（MySQL，396.8s），分层检查 PASS。

### 11.24 60 分钟 CoC 模组「退潮电台」上线（2026-12-29）
- `app/content/packs/core_coc7e/modules/the_ebbtide_station.json`：新增 60 分钟半预设
  原创 CoC 模组（`preset_tier=semi`，目标 60 / 硬上限 90 分钟，1–4 人，推荐 2 人）：
  - 6 个关键节点（铁门/广播室/潮位井/盐井共鸣腔/地下潮钟室/退潮闸口，含分支）；
  - 2 个 NPC（潮位看守人何阿婆、修船匠陈渡），各有知识边界、秘密与口吻；
  - 10 条线索、7 个主题化结局（含 guaranteed/default 兜底）、场景分区与 2 个预设角色
    （苏禾/陈木，均带个人钩子与暗线）；
  - 原创“退潮电台/以名为闸”核心机制，不引入官方规则文本。
- manifest 追加模组与预设角色条目；新增 mock 脚本覆盖 start 与 6 个节点；
  `story_eval.py --all-modules` 5 个模组全部 pass（0 warn / 0 fail）。
- 测试：`tests/test_ebbtide_station.py` 3 项（模组图与脱敏摘要、大厅与建房/跨模组拒绝、
  mock 开局与铁门行动）；相关内容/大厅/预设/故事评测回归 69 passed；
  全量测试 **1137 passed**（MySQL，414.1s），分层检查 PASS（11 层 / 187 模块）。

### 11.25 语义一致性在线策略与运行期趋势（2026-12-29）
- **可配置在线策略**：
  - 语义审核仍默认关闭，启用时 `semantic_review_model` 未显式配置回退 `deepseek_model`；
  - 新增 `semantic_review_sample_rate`（0–1），GameService 按 `room_id+turn_id` 稳定哈希采样，
    同一回合草稿与修订共用同一判定；采样跳过状态为 `skipped(reason=sampled_out)`；
  - 保留 fail-open：模型/网络错误只记录 `status=error`，不阻断主流程；
  - 审核结果补充 `model/latency_ms/error` 元数据。
- **运行期入库**：迁移 `0039_semantic_review_records` 新增 `semantic_review_record` 表
  （只存状态/问题码/模型/延迟/是否阻断/是否修订，不存叙事原文）；
  `semantic_review_platform.record_semantic_review` 在回合事务 savepoint 内写入，
  写入失败不阻断对局；仅记录 `ok/error` 实际调用，disabled/skipped 不落库。
- **质量中台趋势与调优**：
  - `semantic_review_platform.summary(window_days)` 输出总量/通过/矛盾/错误/通过率/
    错误率/问题码/模型/按日趋势/平均延迟；
  - API `GET /api/v1/quality-platform/semantic-reviews` 与 `/quality-platform/summary`
    的 `semantic_review` 字段；质量中台页面新增「语义一致性在线审核」趋势表；
  - `quality_tuning_service.analyze` 纳入 semantic_review evidence；样本足够且
    错误率/矛盾失败率超阈值时给出 `semantic_review:model_errors` /
    `semantic_review:contradictions` 排查或提示词约束建议（阈值配置：
    `semantic_review_tuning_min_samples=5`、`semantic_review_attention_fail_rate=0.2`、
    `semantic_review_attention_error_rate=0.2`）。
- **测试与真实验收**：
  - 新增 `tests/test_semantic_review_online.py` 6 项：采样跳过、成功落库与 summary、
    error fail-open 记录、质量 summary/API/调优建议、错误率建议与采样稳定性、
    disabled 默认行为；
  - 真实 `deepseek-flash` 验收 `scripts/semantic_review_acceptance.py` passed=true
    （6/6：一致叙事放行、明显事实/HP 矛盾检出 3 条、运行期记录入库、summary/by_day 有值），
    产物 `data/golden/eval/semantic_review_acceptance_20261229.json`；
    全量 MySQL 测试 **1143 passed**（443.4s），分层检查 PASS（11 层 / 188 模块）。

### 11.26 测试标准 v2：随机顺序回归 + 覆盖率门禁（2026-12-29）
- 引入 `pytest-cov` 与 `pytest-randomly`；新增 `.coveragerc`（source=app，排除静态与内容资源），
  `.gitignore` 排除覆盖率产物；`pytest-randomly` 默认随机化测试顺序并打印种子便于复现。
- CI 全量测试改为 `python -m pytest -q --cov=app --cov-report=term --cov-fail-under=85`；
  实测全量随机顺序覆盖率基线 **86.6%**（37112 statements / 4967 missed），阈值 85% 预留约 1.6 个百分点缓冲。
- 新增契约测试 `tests/test_test_standard.py` 2 项；完整随机顺序 + 覆盖率门禁运行 **1145 passed**
  （441.5s，86.62% >= 85%）；详见 `docs/memory/2026-12-29_test_standard_v2.md`。

### 11.27 飞轮基线刷新入口与阈值校准（2026-12-29）
- 新增 `flywheel_calibration_service`：扫描 8 个真实基线，输出新鲜度（60 天）、
  样本数（最小 4）、mock/硬门槛健康与每房间指标分布；按
  `max(当前阈值, 1.5 × 房间样本 std)` 给出故事档位阈值建议（不自动改配置）；
  Agent 比较规则抽为 `AGENT_COMPARE_RULES` 共享数据供 compare 与校准共用。
- 新增 CLI `scripts/calibrate_flywheel_baselines.py`、API
  `GET /quality-platform/baselines/calibration`、质量中台校准表与 summary 字段；
  实测报告 `data/golden/flywheel/calibration_20261229.json`：8 基线 fresh/无 mock/
  硬门槛通过，5 个样本不足，1 条阈值复核建议（story_45 max_contradiction_increase 1→2）。
- 新增 `scripts/refresh_flywheel_baselines.py`：真实模型刷新编排（四档故事、split
  agent_story/host、kp/ai_player agent），默认强制最小样本 4，支持 dry-run 与报告；
  真实试跑 story_30 1 房间在 99.5s 因上游 deepseek-flash 402 额度不足失败，已如实记录
  `data/golden/eval/flywheel_refresh_acceptance_20261229.json`，未回退 mock；
  额度恢复后补齐 `story_30` 4 房间基线成功（482.5s，`v4_story_30.json` 已更新，
  promotion=promote，报告 `data/golden/eval/flywheel_refresh_story30_20261229.json`），
  校准报告 `below_min_samples` 5→4（剩余 story_45/story_60/story_long/agent_ai_player）；
  `story_45` 4 房间刷新完成但第 2 间规划一致性硬门槛失败，晋升 reject，旧基线保留，
  新结果写入 `v4_story_45_rejected.json`（报告
  `data/golden/eval/flywheel_refresh_story45_20261229.json`），需先排查
  `story_planning_consistency_ok=false` 未产出原因后再重跑。
- 测试：新增 `tests/test_flywheel_calibration.py` 5 项，相关飞轮回归 24 passed；
  全量随机顺序+覆盖率门禁 **1150 passed**（460.9s，86.63% >= 85%），分层 PASS
  （11 层 / 189 模块）；文档 `docs/memory/2026-12-29_flywheel_baseline_calibration.md`。

### 11.28 story_45 刷新拒绝根因与标题 Agent 并发修复（2026-12-29）
- 排查 `v4_story_45_rejected.json`：失败房间仅 1 回合即走到 `kn_draft`/`ending_generated`，
  `rolling_plan_waves=0`、`consistency_check` 缺失，确认不是规划算法失败，而是
  房间 `run_sheet` 仍是建房的 draft 占位。
- 根因：异步标题 Agent 与开局 finalize 并发覆盖。Title Agent 第一段事务读 draft 后
  调模型；finalize 生成正式故事并提交期间，Title Agent 第二段若基于旧 draft 整行
  提交 `run_sheet_json/state_json`，会把正式故事回滚成 draft。
- 修复：Title Agent 更新使用行锁 `with_for_update=True`；`_finalize_generated_story`
  写回前 `SELECT ... FOR UPDATE` 合并最新 title 字段；新增并发回归测试
  `tests/test_title_finalize_race.py`（已通过），`test_room_character_and_title.py`
  6 passed、`test_character_agent_persistence_and_ai.py` 12 passed。

### 11.29 AI 玩家预设角色禁止重新生成（2026-12-29）
- 需求：AI 玩家（AI PR）一旦正在扮演本房间预设角色池中的角色，不允许重新生成。
- 后端：`RoomService.regenerate_ai_member_character` 前置检查与写入检查均拦截
  `story_source=preset` 且当前 sheet 带 `_pregen_id` 的 AI 成员，返回
  `AI_PRESET_CHARACTER_LOCKED`（409，「AI 玩家扮演的预设角色不允许重新生成」）；
  生成式故事角色仍可重新生成，预设池中的待添加占位角色仍可通过重新生成补齐池中角色。
- 视图：成员增加 `character_preset` / `character_regeneratable` 字段；双前端仅在
  `character_regeneratable !== false && !character_preset` 时显示「重新生成角色」按钮。
- 测试：`tests/test_sleepless_castle.py` 改为断言预设 AI 角色 regenerate 返回 409 且角色不变；
  `test_room_character_and_title.py`、`test_character_agent_persistence_and_ai.py` 断言视图标记
  与生成式可重生；双前端构建通过；全量随机顺序+覆盖率门禁 **1151 passed**
  （386.4s，86.65% >= 85%），分层 PASS（11 层 / 189 模块）。

---

## 十二、平台现状审视（2026-12-29，暂停推进事项后复盘）

> 目的：当前迭代告一段落，停止继续刷新/扩展，先对平台能力、质量治理、运行期风险和下一阶段优先级做一次整体审视。

### 12.1 当前平台能力盘点

- **架构分层**：11 层 / 189 个 `app` 模块（`scripts/layers.py check` PASS），分层契约已固化。
- **规则与内容**：CoC 7e / DnD 5e SRD / Custom D100 三套规则；CoC 预设模组覆盖 30/45/60 分钟
  （第十三声钟、黑鸦堡的雨夜、退潮电台），新增原创预设角色与完整 mock 链路。
- **故事生成与链路**：
  - 生成式故事草稿→开局正式生成（分层/确定性 fallback）、异步标题 Agent、角色 Agent 预览角色；
  - StoryChain 独立层：基线根链、异步新链（不分段生成）、嵌套/迭代、持久/临时链、
    模式可控的角色信息可见性、受控事实/线索授权、回滚与收束、链级质量报告；
  - 动态分支 return/fork/ending，同一故事世界新走向，未走节点归档、回滚、结局生成；
    故事链路开关按预设默认关闭/生成式默认开启，可在房间设置中切换。
- **对局运行期**：行动规划/叙事/检定/结局、回合快照与诊断、动线/分头/团队、暗线线程、
  AI 玩家与 A2A 协作、KP 辅助/KP 只读桌聊、道具 Agent 与道具生命周期、玩法模式
  （调查/饰演）与角色信息可见性策略、叙事确定性校验 + 可选语义一致性审核。
- **质量中台**：
  - 叙事质量评测、分支评测、故事链路评测、其他测评（KP/道具/A2A/角色）、非叙事维度
    （规则/多人/UI E2E/性能）、统一 LLM 用量账本；
  - 运行期语义审核趋势（可采样、fail-open、按日趋势、调优建议）；
  - 负反馈→经验候选卡自动闭环 + 历史反馈幂等回填；经验卡 candidate→validated→active
    回归/归因门禁；A/B 稳定分桶与对比；自动调优（仅经验生命周期，不改提示词/模型）；
  - 飞轮基线校准（新鲜度/样本/阈值建议）与真实模型刷新入口；
  - 真实模型验收脚本与产物（故事链路、分支、语义审核、游玩模式、KP/道具等）。
- **测试与工程**：MySQL 唯一测试库 `trpg_test`，禁止 SQLite；测试标准 v2 落地：
  `pytest-randomly` 随机顺序 + `--cov=app --cov-fail-under=85` 覆盖率门禁；
  最近一次全量随机顺序+覆盖率基线 **1150 passed / 86.63%**；
  CI 含双前端构建、层契约、飞轮 CI、质量周期、浏览器冒烟、全量测试；本机四进程服务健康。

### 12.2 做得好/可复用的根基

1. **多层质量门禁与失败关闭**：确定性硬门槛、LLM rubric fail-closed、故事链路/分支硬门禁、
   经验卡回归/归因、A/B 最小样本，整体从“能跑”升级为“可度量且拒绝伪提升”。
2. **质量闭环已成形**：采样/评测/入库/趋势/调优建议/经验卡/反馈回填/飞轮校准已连成链路，
   且明确边界：自动调优不改代码提示词、不改模型，真实模型不可用不回退 mock。
3. **数据与验收可追溯**：真实模型产物、基线 JSON、校准报告、CI 结果、层治理文档均在仓内；
   测试与验收脚本统一 MySQL 测试库并强制清理/迁移。
4. **产品主线完整**：从故事生成、故事链路新走向、动态分支、到多人/AI 同伴/KP 辅助/道具，
   基本覆盖一局跑团的核心生命周期。

### 12.3 当前主要风险与债务（按优先级）

1. **运行期并发/事务边界（最高优先级）**
   - `story_45` 刷新拒绝已定位为异步标题 Agent 与开局 finalize 的整行 JSON 覆盖竞态；
     已加行锁与标题字段合并，但**修复后的测试尚未执行**。
   - 更深层问题：`GameService.start()` 在 `db_session` 内跨越故事生成 LLM 调用，长时间持有
     房间行/事务；任何后台写者（标题、预取、worker）都可能与整行 JSON 更新竞态。
   - 需要系统性审计所有“读旧 JSON→整行写回”的写者：标题 Agent、故事预取、动态分支、
     异步链任务、自动调优/经验回写、世界时钟等；短期靠行锁，长期应缩短事务
     （LLM 调用在事务外完成，写入采用短事务 + 字段级/版本化更新）。
2. **基线刷新与真实模型额度**
   - `story_30` 已补齐 4 房间；`story_45` 因上述竞态被质量门禁 reject（未覆盖旧基线）；
     `story_60`、`story_long`、`agent_ai_player` 仍未补齐；`below_min_samples=4`。
   - 真实模型刷新易受配额/超时影响，需要可重试/断点续跑与额度告警；
     `story_45 max_contradiction_increase` 校准建议 1→2 尚未应用。
3. **运行期质量覆盖仍不均**
   - 语义审核默认关闭且只给趋势/调优建议；普通回合没有逐次在线 rubric；
   - 角色 Agent、A2A、规则验收等仍部分依赖离线 JSON；
   - `quality_tuning_service` 自动动作仍限经验生命周期，未自动改提示词/模型（有意边界，
     但需要人工审批/发布流程承接建议）。
4. **规则与内容完整度**
   - CoC 仍缺法术/典籍/神话代价、技能成长与单局结算、环境/追逐/载具/毒病溺水坠落、
     规则数据对照黄金测试、更多 30/45 分钟模组；
   - 简化战斗/疯狂按既定边界未做护甲减伤、高级火器、长期护理、部分 UI 操作。
5. **测试与发布工程**
   - 真实模型验收仍是手工/脚本触发，CI 为 mock/确定性门禁；
   - 阈值多为经验配置（60/70/3.5/0.25 等），统计校准刚起步；
   - 覆盖率为行覆盖 86.63%，无按文件/分支覆盖率与变异测试；全量测试约 7–8 分钟。
6. **生产运维与前端**
   - 默认前端仍是 legacy，React 完整对局 E2E 覆盖不足；
   - 共享 Redis 未实连（需授权）、缺多进程/长局压测、备份恢复演练、统一监控告警与成本预算硬门禁；
   - 客户端/服务端状态 JSON 版本与迁移治理仍需持续约束。

### 12.4 建议的下一阶段顺序（审视后的结论）

1. **先收口并发/事务正确性**：验证标题竞态回归测试 → 全量回归 → 重跑 `story_45` 4 房间；
   随后将 `start` 正式故事生成移出长事务，审计并收口所有后台 JSON 写入竞态。
2. **再补基线证据**：在额度窗口内完成 `story_45/60/long/agent_ai_player` 与派生 Agent 基线，
   应用/复核校准阈值，把校准报告纳入周期体检而非一次性脚本。
3. **补齐质量覆盖与产品缺口**：语义审核策略（按房间/采样/预算）、运行期 rubric/其他测评实时化；
   CoC P1 规则与更多模组、前端 React 主流程 E2E。
4. **最后做生产化**：Redis 实连（经用户授权）、并发/长局压测、备份演练、监控与成本告警。

### 12.5 当前状态结论

平台已经具备较完整的“故事生成→故事链路→对局→质量评测→反馈/经验→基线校准”闭环，
工程门禁和测试标准明显强于早期版本；当前最薄弱的不是功能数量，而是**运行期并发事务边界、
真实模型证据补齐与生产化运维**。在解决并发竞态和验证 `story_45` 之前，不建议继续堆叠新功能。

---

## 十三、Agent Runtime 升级专项（资深 Agent 开发视角评审后计划）

> 来源：对当前平台的 Agent 工程化审视（2026-12-29）。
> 原则：本专项不再以增加 Agent 数量为主要目标，而是把现有 Agent 能力升级为
> **可恢复、可观测、可并发、可度量、可权限治理的 Agent Runtime**。
> 所有工作项完成后都必须通过自动测试与验收，未验收不得标记完成、不得继续堆叠新功能。

### 13.0 统一 Definition of Done（每个工作项都必须满足）

1. **代码与边界**：实现落在正确的层（`domain/application/infrastructure/api`），
   不新增无说明硬编码；规则/工具/配置数据化；不修改同级项目。
2. **自动测试**：
   - 新增/更新单测与集成测试；涉及并发、事务、后台任务、异步流水的必须包含
     并发/竞态/幂等回归测试；
   - 全量 MySQL 测试通过（`pytest -q --cov=app --cov-report=term --cov-fail-under=85`，
     随机顺序、禁止 SQLite）；
   - `python scripts/layers.py check` PASS；改动前端时 legacy + React 构建/类型检查通过。
3. **真实模型验收（涉及 LLM/Agent/对局/故事/质量评测的工作项）**：
   - 使用真实 `deepseek-flash`（或明确指定的真实模型）运行对应验收脚本/新房间；
   - 验收产物写入 `data/golden/eval/` 或 `data/golden/flywheel/`，必须含模型、场景、
     关键输出、检查项与 `passed`；
   - 真实模型不可用/额度不足时如实记录失败，不得回退 mock 并宣称通过；
   - mock 仅允许用于 CI/单测链路，不能作为验收结果。
4. **可观测与文档**：新增/变更的指标、事件、用量、trace、错误码进入快照/质量中台/日志；
   更新对应 `docs/memory/` 文档与本演进计划状态。
5. **门禁**：该项对应验收矩阵中的全部检查为 true，且无新增回归，方可进入下一项。

### 13.1 工作项与优先级

#### P0-1 运行期并发与事务边界收口（最高优先级，进行中）
- 内容：
  - 验证并保留标题 Agent/finalize 并发修复回归（`tests/test_title_finalize_race.py`）；
  - 将 `GameService.start()` 正式故事生成移出数据库长事务（短事务读状态 → 事务外
    LLM 生成 → 行锁/版本校验 → 短事务写回）；
  - 系统审计所有整行 JSON 写入者：TitleAgentService、StoryPrefetchService、
    ActionOption 后台线程、AgentJob/StoryChainJob、动态分支/新链、世界时钟、
    经验/调优回写；
  - 引入 `state_version`（或等价乐观并发）与字段级/受控 patch 写回，禁止旧快照覆盖新状态；
  - 统一房间写者锁/租约策略与并发测试。
- 验收矩阵：
  - 自动测试：标题/finalize 竞态测试、至少 2 个写者并发写状态测试、长事务锁时间测试、
    全量随机顺序+覆盖率测试、layers check；
  - 真实模型验收：`deepseek-flash` 重新执行 `story_45` 4 房间刷新，4 间均生成正式节点、
    `story_planning_consistency_ok=true`、无 `kn_draft/ending_generated` 兜底、晋升门禁通过；
  - 产物：刷新报告 + 新 `v4_story_45.json` + 校准报告更新。

#### P0-2 异步任务统一到持久任务边界
- 内容：Title Agent、Story Prefetch、Action Option 等进程内线程/线程池任务逐步收口到
  AgentJob/outbox/Worker；统一优先级、重试、超时、取消、租约、幂等键与崩溃恢复。
- 验收矩阵：
  - 自动测试：任务入队/认领/失败重试上限/超时/取消/幂等/多 Worker 竞争、全量测试；
  - 真实模型验收：标题生成、故事预取/生成、行动选项在真实模型下经持久任务或受控同步路径
    正常完成，产物记录任务状态与用量；
  - 进程重启/中断模拟测试通过，不丢任务、不重复写房间。

#### P1-1 Agent Runtime 显式状态机/图编排抽离
- 内容：抽出显式 Agent Runtime 节点图（load context → plan → tool loop → validate →
  narrate → persist），状态类型化并带版本；支持 checkpoint/retry/cancel/超时/重放；
  `GameService` 退化为用例门面，继续拆出行动编排/叙事/工具/状态写回职责。
- 验收矩阵：
  - 自动测试：状态转移/非法转移/中断恢复/重试/取消/并发锁/单测 + 原有对局回归全过；
  - 真实模型验收：AI 主持与人类 KP+AI 辅助各 1 局真实 `deepseek-flash` 新房间，
    行动、检定、线索、结局、快照、工具调用与恢复路径正常；
  - 产出重构说明、迁移边界与性能/延迟对比。

#### P1-2 工具注册插件化与统一权限元数据
- 内容：工具元数据化（read/write、幂等、风险级别、可见性、允许 Agent/phase、
  是否需确认），统一 Policy Guard 而非仅依赖 handler 校验；拆分 `registry.py` 巨型文件。
- 验收矩阵：
  - 自动测试：工具 schema/权限越权/不可见工具调用/幂等重试/规则回归；
  - 真实模型验收：新房间行动中工具调用全部经 Policy Guard 且合法，记录 tool_calls 快照；
  - 兼容性：既有工具契约与规则测试全部通过。

#### P1-3 Prompt / Context 统一版本与契约测试
- 内容：Prompt 模板集中注册（template_id/version/hash）；上下文裁剪抽纯函数并按
  viewer/play_mode 做泄露契约测试；记录每次 LLM 调用 prompt hash/agent/phase/model/budget。
- 验收矩阵：
  - 自动测试：隐藏字段序列化前不进入 payload 的契约测试、黄金上下文快照、模板 hash 稳定性；
  - 真实模型验收：调查/饰演两种模式真实故事生成与对局各 1 局，验证隐藏角色信息全程不可见
    且可见信息正常；
  - 质量中台可查询 prompt 版本/hash 与用量归因。

#### P1-4 统一 Trace 与成本/预算硬控制
- 内容：`trace_id` 贯穿 API→动作锁→Agent 节点→工具→LLM→快照/事件→后台任务→A2A；
  按房间/Agent/用户/时间窗配置 token 与成本预算、超限降级/拒绝与告警。
- 验收矩阵：
  - 自动测试：trace 关联完整性、预算计算/熔断/降级/告警、用量账本一致性；
  - 真实模型验收：真实对局/刷新产生完整 trace 与用量记录，预算门禁按配置生效；
  - 质量中台趋势可展示成本/预算命中。

#### P2-1 多 Agent 协作运行时
- 内容：A2A 消息 schema/版本、循环与死锁保护、统一上下文投影协议、Agent 任务优先级；
  明确单写者与只读观察者边界。
- 验收矩阵：
  - 自动测试：消息契约、循环调用拦截、并发协作、可见性隔离、A2A 回归；
  - 真实模型验收：AI 玩家/KP 辅助/主持人/角色 Agent 协作各 1 局，无越权/串线/死循环。

#### P2-2 评测/LLMOps 自动化收口
- 内容：评测数据集与基线版本化；rubric evaluator 校准与隔离；在线 canary + 自动回滚阈值；
  评测任务持久化与额度不足排队；补齐尚未达标基线样本并应用/复核校准阈值。
- 验收矩阵：
  - 自动测试：评测任务队列、可重复性、归因/门禁/回滚逻辑；
  - 真实模型验收：完成 `story_45/60/long/agent_ai_player` 及派生 Agent 基线样本；
    `calibrate_flywheel_baselines.py --strict` 无样本不足/过期；真实模型 rubric 与
    语义审核趋势有新增记录；
  - 报告说明阈值是否调整及依据。

#### P2-3 可维护性与产品后续（在 P0/P1 收口后按序）
- 拆分巨型文件（`game_service.py`、`tools/registry.py`、`character_agent_service.py`、
  `story_generator_service.py`），保持每步有回归测试；
- 之后再做 CoC P1 规则/更多模组、React 完整对局 E2E、Redis 实连（需授权）、
  并发压测与监控告警。

### 13.2 交付顺序与检查点

1. **先 P0-1**：修复验证通过 → 重跑 `story_45` 成功 → 再动架构；
2. **P0-2**：持久任务统一；
3. **P1-1/P1-2/P1-3/P1-4**：Runtime/工具/Prompt/Trace 与成本；
4. **P2-1/P2-2**：多 Agent 协作与 LLMOps 自动化；
5. **P2-3**：可维护性与产品内容。

每一阶段结束必须更新本演进计划状态、测试结果与真实模型验收产物；任一项测试或验收失败，
不进入下一阶段。

### 13.3 当前状态

- P0-1：**已完成（2026-12-30）**。
  - `room.state_version`（迁移 0040）+ 条件更新乐观并发 + 冲突时顶层字段受控
    patch 合并（同字段冲突抛 `ROOM_STATE_CONFLICT`）；`lock_room` / `patch_state` /
    `patch_run_sheet` 行锁受控写入；
  - `GameService.start()` 拆分为短事务：正式故事生成/预取等待在事务外，写回行锁
    读最新状态并合并受控字段；开场上下文在写锁释放后组装；
  - 后台/异步写者审计收口：标题 Agent、故事链路任务、世界时钟、AI 玩家/轮次超时、
    角色 Agent、筹备角色、回合快照恢复、检查点恢复、内容视图回填、叙事试玩注入；
  - 飞轮对比门禁修复：跨房间求和计数量按 `summary.rooms` 归一化后比较，支持
    `story_tier_baseline.py --rejudge` 重判已有真实模型报告；
  - 自动测试：新增 `tests/test_room_concurrency.py` 4 项 + 飞轮归一化/重判 2 项；
    全量 MySQL 随机顺序+覆盖率 **1157 passed / 86.62%**；layers PASS；
  - 真实模型验收 `deepseek-flash` story_45 4 间刷新重判通过：4/4 正式节点、
    `story_planning_consistency_ok=true`、无 `kn_draft/ending_generated`、
    `promotion=promote`；`v4_story_45.json` 更新为 4 房间、校准 `below_min_samples=3`；
    产物 `data/golden/eval/p0_1_story45_acceptance_20261230.json` passed=true；
  - 文档 `docs/memory/2026-12-30_p0_1_concurrency_and_transaction.md`。
- 剩余风险（后续项）：`resolve_node` 动态分支/新链规划 LLM 仍可能在请求会话事务内
  执行（已有版本化写入保护，不再整行覆盖但仍是长事务）；`act` 内 perspective 调用
  所在事务边界可在 P1-1 Runtime 抽离时继续缩短。
- 其余工作项：待办（按 14.7 顺序进入 14.8A RAG 结构化日志/回放/评测）。

---

## 十四、执行顺序与架构决策整合（2026-12-29）

> 本节整合：当前平台状态、叙事质量提升与高并发的优先级、LangGraph / Kafka / Redis
> 选型结论、DnD/自定义影响边界、Unity 前端及后端接入时间点。
> 第十三节统一 Definition of Done（自动测试 + 全量覆盖率门禁 + 真实模型验收）继续适用于本节所有工作项。

### 14.1 当前状态基线（截至 2026-12-30）

- 架构：11 层 / 194 个 `app` 模块，`scripts/layers.py check` PASS。
- 测试：全量随机顺序 + 覆盖率门禁 **1191 passed / 86.75% 覆盖率**；MySQL 唯一测试库，禁止 SQLite。
- 最近功能与质量进展：
  - 语义一致性在线审核趋势与调优建议已上线并真实验收通过；
  - 反馈→候选经验卡自动闭环 + 历史反馈幂等回填已上线；
  - 60 分钟 CoC 半预设模组「退潮电台」已上线，`story_eval --all-modules` 全 pass；
  - 道具 Agent 在线质量评测、飞轮基线校准/刷新入口已上线；
  - AI 玩家扮演预设角色禁止重新生成已落地（双前端构建通过）。
- 基线与运行状态：
  - P0-1 已完成：房间状态乐观并发/版本化写入、`start()` 长事务拆分、后台写者收口；
    详见 `docs/memory/2026-12-30_p0_1_concurrency_and_transaction.md`；
  - `story_30`、`story_45` 均已 4 房间 `deepseek-flash` 刷新成功（story_45 因样本数
    归一化门禁修复后重判 promote，4/4 正式节点与规划一致性通过）；
  - 基线校准 `below_min_samples=3`（`story_60/long/agent_ai_player` 待补），
    `threshold_review_count=0`；
  - 本机 dev_up 四进程重启后健康 200；默认前端仍 legacy（`FRONTEND_MODE=legacy`），React 已构建。

### 14.2 核心判断：叙事质量 vs 高并发

**优先级：并发正确性（短期）→ 叙事质量专项（紧凑迭代）→ 高并发/持续运营基础设施（质量达标后）。**

理由：

1. **并发正确性是质量前提，不是高并发优化**
   - 标题/finalize 竞态会让正式故事被 draft 覆盖，直接破坏故事质量、基线样本和评测可信度；
   - `GameService.start()` 长事务跨 LLM 调用、后台整行 JSON 覆盖属于正确性风险，必须先在 P0-1 收口；
   - 在这之前先建 Kafka/多实例只会放大错误与成本。
2. **评测中台是“仪表盘 + 刹车 + 回归系统”，不是自动质量发动机**
   - 能力：可量化硬门槛/失败码/rubric 维度、发现失败模式、回归门禁、A/B、经验卡闭环、
     语义审核趋势、真实模型验收、基线校准；
   - 局限：不能自动提升创意/文学质量；当前指标偏结构化，“不犯错”不等于“好玩/印象深刻”；
     同源 LLM 评审可能有偏差，样本/阈值仍需校准；自动调优不改提示词/模型；
   - 因此质量提升必须建立闭环：**定义质量 bar → 人类/玩家偏好样本 → rubric 校准 →
     定位主要失败模式 → 改生成提示词/分层策略/模型/审查规则/经验约束 → 同档真实模型回归 →
     A/B/在线反馈 → 回滚门禁**。
3. **高并发/持续运营基础设施放在质量达标之后**
   - 故事质量不过关时先扩并发，只会把差体验更快、更大规模地放大并消耗更多模型成本；
   - 质量达标信号：硬门槛失败率接近 0、同档真实模型无回归且关键指标稳定、人工/玩家抽样满意、
     A/B 有可重复提升、最差 20% 样本无明显破体验问题。

### 14.3 叙事质量专项计划（插入在 P0-1 之后，优先于高并发）

**目标**：把评测中台从“发现问题”推进到“可重复地提升故事质量”。

1. **建立质量 bar 与评测样本**
   - 按预设/生成式、30/45/60 分钟、调查/饰演分层；
   - 建 30–100 条分层评测集与固定留出集，包含好/中/差样本、真实玩家反馈原因标签；
   - 关注硬门槛失败率、rubric 维度、最差 20% 尾风险，而非只看平均分；
   - rubric 与人类标注做一致性校准，避免只看同一模型自评。
2. **识别并逐项攻破主要失败模式**
   - 常见方向：模板化重复、线索同构/反证缺失、NPC 扁平、节奏失衡、结局价值选择弱、
     核心机制只作装饰、矛盾/事实漂移；
   - 每项改动落到具体生成/审查机制（提示词、分层生成、约束检查、经验卡 active 约束、
     一致性修订、模型/参数选择），不靠写死模板文案；
   - 每项改动绑定“失败模式 → 预期指标 → 回归用例”。
3. **迭代与门禁**
   - 真实模型 `deepseek-flash` 同档对照（baseline vs candidate），复用飞轮/回归/A-B；
   - 配硬门槛与 rubric fail-closed 门禁；阈值/样本经校准报告复核；
   - 每轮记录模型、场景、关键输出、指标差异、结论与是否推进/回滚；
   - 人类偏好/盲评作为 LLM rubric 的必要补充；在线小流量 canary 后再扩大。
4. **质量达标后再进入规模化**
   - 质量专项验收通过后，再投入 P0-2 持久任务强化、Redis 协调、多实例与压测。

### 14.4 架构与中间件决策

1. **LangGraph**：不作为必需依赖，不整体重写
   - 默认：自研薄 Agent Runtime（显式状态机 + typed state/version + checkpoint/retry/cancel），
     通过 `AgentRuntimePort` 隔离；
   - LangGraph 只借鉴“显式节点图/checkpoint/human-in-loop”思想；P1-1 可选一个复杂流程
     （故事分层生成/动态分支/多 Agent 协作）做时盒 PoC；
   - PoC 需验证自定义 MySQL checkpointer/恢复、DeepSeek 流式/JSON、用量/成本入账、
     延迟/稳定性/测试复杂度；收益不明确就保持自研，局部可采用也只作为内部适配器；
   - 业务状态、事务、工具权限、可见性、质量门禁始终归平台，不交给框架。
2. **Kafka**：当前不需要，后续按事件总线需求再评估
   - 任务调度默认继续 MySQL outbox/AgentJob/Worker（租约、重试、超时、取消、幂等、死信）；
   - 出现高吞吐事件流、多消费者独立消费、需要回放审计/分析或服务拆分时再引入 Kafka，
     且只作为事件总线/审计流，不替代 MySQL 真相源与任务状态；
   - 中间阶段可选 RabbitMQ/SQS/Redis Streams 处理任务队列语义，按实际吞吐压测决定。
3. **Redis**：比 Kafka 更早需要，定位协调/加速层
   - 用于多实例房间行动锁/租约、限流/配额/幂等键、WebSocket 多实例广播、
     热点与阶段缓存（已有接口但尚未实连共享 Redis，实连需用户授权）；
   - MySQL 保持唯一真相源；Redis 故障时业务可降级回 MySQL，不能造成状态不可恢复；
   - 需配 Sentinel/Cluster、持久化、监控；在质量达标且准备多实例运营时接入。
4. **持续运营基础（比中间件更优先）**
   - 鉴权/租户隔离、备份恢复演练、模型供应商切换/限流/熔断、内容安全与隐私、
     监控告警/日志脱敏/SLO、灰度发布与版本兼容、回滚预案。

### 14.5 DnD / 自定义规则调整的影响边界

- **总体正面**：Runtime 分层/Tool 插件化/Policy Guard/Prompt 版本化后，DnD 与 Custom
  规则更容易独立扩展，不再靠堆 `registry.py`/`game_service.py` 分支。
- **必须遵守**：
  - Runtime 公共层不得写死 CoC/Custom 特定状态或工具假设，必须经 ruleset 适配层；
  - `state_version`/typed state 提供旧房间兼容或迁移，不破坏历史 DnD/Custom 房间；
  - 工具契约、角色表单、派生值、检定/伤害规则有黄金回归；
  - 每次 P0/P1 大改后，CoC / DnD / Custom（v1/v2）各跑真实 `deepseek-flash` 新房间验收
    或规则回归，不能只验 CoC；
  - 故事生成/内容包不把 `custom_lighthouse`、`core_coc7e` 等路径写死进 Agent 流程。
- **节奏**：低风险 DnD/Custom 规则/内容调整可在 P0 期间继续，但必须有定向测试；
  大规模 DnD/Custom 新规则体系/新工具大改等 P1-1/P1-2 稳定后再做，避免返工。

### 14.6 Unity 前端与后端接入时间点

- **后端不需要另起一套**：现有 FastAPI REST `/api/v1` + WebSocket `/ws/rooms/{id}`
  就是 Unity 的后端；核心是稳定玩家端契约。
- **时间顺序**：
  1. 现在~P0：补《玩家端 API / WebSocket 契约 v1》草案 + JSON Schema/契约测试：
     SessionView/MemberView/Event/错误码/WS `seq` 重连补拉/动作幂等/认证刷新/CORS-WSS/
     隐藏字段策略；不开发正式 Unity，也不为 Unity 复制后端；
  2. P0 + P1（Runtime/并发/持久任务/可见性/trace 稳定）后：冻结玩家端契约 v1，
     开始 Unity 垂直切片（登录/大厅/建房/准备/开局/行动/流式或增量/重连/检定/道具/分支）；
     后端只做向后兼容增量字段/接口和 Unity 实际发现的缺口；
  3. P2 中期完成主要对局流程内部试用；通过功能对齐、E2E、真实模型验收、性能/包体/中文
     渲染/移动适配后，再通过 feature flag 切换默认入口，保留 legacy/React 回退；
  4. 质量中台/调试后台继续留 Web，不必搬进 Unity。
- **Unity 技术注意**：WebGL 需评估包体/加载/WSS/音频/中文文本渲染/移动内存；原生客户端重点
  token 刷新、离线重连、版本兼容与发布渠道；契约是边界，不暴露内部 `state_json` 结构。

### 14.7 更新后的总执行顺序（覆盖/补充 13.2）

1. **P0-1 并发/事务正确性收口**：重跑 `story_45` 验证修复、`start()` 移出长事务、
   后台整行 JSON 写者审计、并发回归与全量验收；
2. **叙事质量专项**（与必要的 P0-2 持久任务可靠性支撑并行）：
   人类偏好集/rubric 校准/失败模式修复/同档真实模型回归/A-B；质量达标前不做规模化；
3. **P0-2 / P1 Agent Runtime 基础**：持久任务、薄 Runtime、工具权限、Prompt/Context 版本、
   Trace/成本预算（与质量直接相关的 Prompt/Context/Trace 可提前并行）；
4. **P2-1/P2-2 多 Agent 协作与 LLMOps 自动化**：评测任务持久化、canary/回滚、
   基线样本补齐；LangGraph PoC 仅在 P1-1 按需评估；
5. **质量达标后：高并发与持续运营**：Redis 协调、多实例、压测、监控告警/成本预算；
   必要时评估 RabbitMQ/SQS/Redis Streams/Kafka；
6. **P2-3 可维护性与产品内容**：巨型文件拆分、CoC P1 规则/更多模组、Unity 对齐切换。

每一项仍必须满足第十三节 DoD：自动测试（含并发/幂等回归）、全量 MySQL 随机顺序+覆盖率门禁、
layers check、前端构建（如改动）、真实 `deepseek-flash` 验收产物与文档更新；失败不得进入下一项。

### 14.8 叙事质量专项补充：分层语义记忆与 RAG 日志召回闭环（2026-12-29 接受）

> 背景：生成侧已有阶段生成（theme→world→characters→outline 等），但运行期上下文压缩仍是
> 固定窗口截断 + 前缀摘要；RAG 虽已有基础命中/注入/使用指标，但缺结构化日志与日志驱动召回闭环。
> 两项均归入 14.3 叙事质量专项，先于高并发基础设施实施；统一适用第十三节 DoD
> （自动测试 + 全量 MySQL 随机顺序/覆盖率门禁 + layers check + 真实 `deepseek-flash` 验收）。

#### 14.8.1 工作项 A：RAG 结构化日志、回放与召回评测（先做，低风险观测先行）

- **目标**：让每次检索都可查询、可脱敏回放、可判断召回/注入/使用是否正确，为后续召回优化提供可验证数据。
- **日志内容**（关联 `room_id/turn_id/node_id/chain_id/trace_id`）：
  - 查询原文（脱敏后）、规范化查询、指代词、抽取实体；
  - 过滤条件：事件类型、可见性、时间范围、分支/链路；
  - 候选事件：事件 ID、分数、来源（keyword/vector/recent/single_char）、排名；
  - 去重记录：被最近消息去重的事件 ID 与原因；
  - 注入结果：进入 prompt 的 ID、字符数/预算、prompt section 位置；
  - 模型使用判定：词面/语义命中、语义状态与阈值、未使用；
  - 延迟、embedding token、失败原因、脱敏计数。
- **安全与存储**：日志只存脱敏文本/哈希/事件 ID，不存暗线秘密原文；字段与现有
  `TurnSnapshot`/事件/质量中台可关联；明确保留期与清理策略。
- **交付**：日志 schema + 写入/脱敏 + API/质量中台 RAG 趋势查询 +
  离线回放/统计脚本 + 标注检索评测集骨架（查询→应命中事件）。
- **验收**：
  - 自动测试：日志 schema、脱敏/无秘密泄漏、过滤/去重记录、回放幂等、统计聚合；
  - 真实模型验收：`deepseek-flash` 长局房间（含回指类问题）日志可查询回放，
    可定位 hit/inject/use 各环节；
  - 不改变默认检索/生成行为，先保证观测不引入回归。

#### 14.8.2 工作项 B：分层语义记忆 / 阶段语义截断

- **目标**：把运行期上下文压缩升级为按故事结构组织的分层记忆，替代偏机械的前缀截断。
- **层级**：
  1. **回合层**：最近 2–4 条消息保留原文，保证短期指代与语气连续；
  2. **小阶段**：单个节点/次要节点/恢复节点/动态节点的过程摘要；
  3. **大阶段**：两个关键节点之间或一个 Act 的摘要，聚合小阶段与关键事件；
  4. **全局层**：故事主线、当前目标、未解决伏笔/线索/承诺、关键关系、核心事实、结局约束。
- **规则与边界**：
  - 分段由 `key_nodes/links/acts/蓝图/节点 kind/resolved_nodes` 等数据推导，不写死
    中文节点名或 CoC/Custom 专属逻辑；
  - 分支/新链/临时分支摘要按作用域隔离，回滚恢复父阶段摘要，归档分支不泄漏进主线；
  - **权威状态不被摘要替代**：`state_json`、线索、事实、NPC 秘密、伏笔账本仍是真相源；
    摘要只作记忆视图，必须带 `turn_id/event_id/node_id` 来源可追溯并可与账本校验；
  - LLM 语义摘要失败/超时走确定性摘要 fallback；摘要异步任务在短事务外生成
    （节点边界触发，不阻塞回合、不在长事务内调 LLM），先写确定性摘要再版本化替换；
  - 摘要不得泄漏秘密/不可见角色；按 GM/玩家视角与玩法模式脱敏；
  - 与账本/状态冲突的摘要丢弃或回退确定性摘要，避免摘要幻觉污染上下文。
- **交付**：阶段划分领域模块、持久化表/迁移或事件存储、摘要生成/版本/回滚、
  ContextService 分层预算装配、预算/来源观测。
- **验收**：
  - 自动测试：阶段划分、摘要字段完整性、确定性 fallback、秘密/隐藏角色不泄漏、
    分支回滚隔离、摘要与线索/事实账本一致性、预算选择、长局 token 对比；
  - 真实模型验收：`deepseek-flash` 45/60 分钟新房间对比（后续补样本）：
    prompt 历史 token/字符下降，同时 `required_fact_recall_avg`、`core_clue_acquisition_rate`、
    矛盾数、结局连贯性不退化；不能只证明 token 变少。

#### 14.8.3 工作项 C：基于 RAG 日志的召回增强闭环（A 完成后、B 并行/随后）

- **目标**：用日志和标注评测集驱动检索优化，而不是凭感觉调参。
- **流程**：
  1. 从日志筛选 `hits=0`、`injected=0`、`used=0`、高回指低召回、后续错过事件；
  2. 建标注集，测 Recall@K / Precision / MRR；
  3. 调优：事件类型权重、中文 bigram/单字兜底阈值、指代查询改写、
     时间/实体过滤、去重策略、可选向量/混合检索与 rerank 权重；
  4. 正样本（使用成功）/负样本（注入未使用）用于离线校准；
  5. 固定标注集 + RAG on/off 配对真实房间 A/B，通过质量/成本门禁才更新默认配置，
     不在线根据单条日志直接改提示词/权重。
- **验收**：
  - 自动测试：日志回放 → 统计 → 调参比较的可重复性、无秘密泄漏；
  - 真实模型验收：RAG on/off 同种子/同模型多局对照，记录
    `required_fact_recall_avg / core_clue_acquisition_rate / conclusion_formation_rate /
    contradictions / rag_hit/injected/used / tokens / latency`；
  - 标注检索集 Recall@K 与真实房间质量指标有可重复提升，且延迟/token 不显著恶化。

#### 14.8.4 执行顺序（更新后的质量专项）

在 14.7 总顺序中，14.3 质量专项内部细化为：

1. **P0-1 并发/事务正确性收口**（前置必须完成：`story_45` 重跑验证、`start()` 移出长事务、
   后台整行 JSON 写者审计）；
2. **工作项 A：RAG 日志/脱敏/回放/统计 + 标注评测集骨架**（观测先行，不改默认行为）；
3. **工作项 B：分层语义记忆/阶段语义截断**（含异步摘要/确定性 fallback/分支隔离，
   与 P1-3 Prompt/Context 版本化对接）；
4. **工作项 C：基于日志的 RAG 召回调优与真实模型 A/B 验证**（A/B 产生稳定提升后才改默认配置）；
5. **质量专项整体验收**：全量随机顺序+覆盖率门禁、layers、真实 `deepseek-flash` 长局验收产物、
   人工/玩家抽检、最差 20% 尾风险检查均通过后，才进入高并发/持续运营基础设施建设。

### 14.9 Agent 间交互监测与自纠错反馈补齐（2026-12-29 审视后纳入）

> 对应第十三节 P2-1「多 Agent 协作运行时」与 P1-4「统一 Trace」；
> 当前评估：监测已有 A2A 事件/指标/快照/用量基础，单环节自纠错已有，
> 但跨 Agent 的“反馈路由 → 修正重试 → 验证 → 沉淀”闭环尚未完成。
> 所有工作项继续适用第十三节统一 DoD。

#### 14.9.1 现状

已有：
- A2A 事件协议：`a2a.requested/responded/retried/rejected/failed/feedback`，
  带 `request_id/trace_id/from_agent/to_agent/task`，写入事件日志（canon=false）；
- `A2AMetricsService` 按 `(from,to,task)` 汇总成功率、重试率、p50/p95、tokens、
  feedback accept/revise/reject 与原因；
- `AgentJobWorker` 重试/退避/超时回收/最大尝试，失败写 `a2a.responded` + `a2a.feedback`
  （revise/reject）；
- 道具 Agent 写同步 A2A requested/responded/feedback；TurnSnapshot 保存 `a2a_chain`；
- 局部自纠错：行动 plan retry、叙事确定性校验 + 语义审核修订 + 安全兜底/回滚、
  故事阶段重试/审查修订/一致性修订/生成门禁、故事链路预校验/失败评测/重试/取消/超时、
  角色 Agent fallback trace/质量告警、失败评测/负反馈→候选经验卡、调优建议。

主要缺口：
1. `a2a.feedback` 目前偏被动遥测：没有统一消费者把 `verdict=revise/reject +
   reason_code/issues/suggested_fix` 路由回调用方/目标 Agent 做带修正提示的有界重试；
   系统自写反馈的 `suggested_fix` 多为空，重试基本是 AgentJob 原样重跑；
2. A2A 协议覆盖不均：host→character/branch/KP assist/KP OOC/AI 玩家/action option、
   story→review/consistency/semantic reviewer 等大量交互走直接调用/局部 trace，
   未统一为全量 A2A 事件，指标口径不完整；
3. 缺统一多 Agent 交互契约：schema/version、调用深度/循环/死锁保护、
   agent pair 超时/重试/限流、幂等键与副作用防护（尤其写状态类 Agent 重试）；
4. 缺实时运营监测/告警：按 agent pair 的成功率/重试率/revise/reject/p95/token/失败原因
   看板、异常阈值告警、AgentJob 失败死信队列查询/人工重放、全链路 trace 强制关联；
5. A2A feedback 未深度接入经验卡/调优/回归用例/自动验证修复是否有效；
   `suggested_fix` 不得直接自动化改状态或代码，需要受控验证。

#### 14.9.2 目标与工作项

1. **统一 Agent 交互契约与全量 trace**
   - 所有 Agent 调用（同步/异步/工具/审查/辅助）统一产生 `AgentInteraction` 事件/span：
     `trace_id/request_id/from_agent/to_agent/task/input_hash/output_hash/status/error_code/
     retry_count/latency_ms/tokens/model/prompt_version/feedback`；
   - 与 LLM 用量账本、TurnSnapshot、事件日志、A2A 指标、质量中台统一关联；
   - 保留 `canon=false`、秘密/私密信息脱敏与可见性边界；
   - 定义请求/响应 schema 与版本，兼容现有 A2A 事件。

2. **结构化反馈与有界自纠错路由**
   - 建立错误/反馈分类码：`schema_invalid / timeout / contradiction / duplicate /
     policy_reject / low_quality / tool_failed / ...`；
   - `revise`：生成结构化 issues + suggested_fix（脱敏），回流给上游/目标 Agent
     进行有界带修正提示重试（max attempts 配置化，记录每次修正是成功/无效）；
   - `reject`：不静默重试，升级质量中台/失败评测/人工确认；
   - 写状态类 Agent 统一幂等键与副作用防护，重试不得重复落库/重复发事件；
   - 调用深度/循环/死锁保护，agent pair 超时/限流/最大调用次数配置化。

3. **监测、告警与死信运营**
   - 质量中台新增 Agent 交互看板：按 agent pair/task/模型/规则集的
     success/retry/revise/reject、p95、token/成本、失败原因 TopN、趋势；
   - 阈值纳入质量调优建议/attention（如重试率、失败率、反馈 reject 率异常）；
   - AgentJob 失败任务进入可查询/可人工重放的死信视图；
   - 不保存秘密原文；日志/看板做脱敏与保留期。

4. **反馈闭环学习**
   - A2A feedback 的 reason_code/suggested_fix 接入候选经验卡、调优建议与回归用例；
   - 修复效果必须经回归/真实模型验收；自动只做经验卡生命周期，不自动改提示词/模型/状态代码；
   - 记录“修正前后”指标，验证反馈闭环确实有效。

#### 14.9.3 执行顺序

- 统一交互契约/schema、trace_id 贯穿与全量事件采集：依赖 P1-4（统一 Trace）并行推进；
- 反馈路由/有界修正重试/幂等/循环保护：放入 P2-1 多 Agent 协作运行时；
- 看板/告警/死信/反馈闭环学习：P2-1 完成后与 P2-2 LLMOps 自动化衔接；
- 在此之前先完成 P0-1 并发正确性收口与 14.8 叙事质量专项（RAG 日志/分层语义记忆/RAG 调优）。

#### 14.9.4 验收矩阵

- 自动测试：
  - 全部 Agent 交互统一事件/trace 关联完整性、schema 版本兼容、脱敏无秘密泄漏；
  - 注入 schema 错误/超时/拒绝/低质量/重复调用：验证 revise 带 issues 重试、reject 升级、
    幂等不重复写状态、调用深度/循环保护、死信可查询与重放；
  - A2A 指标/看板/告警阈值/调优建议一致性；全量 MySQL 随机顺序+覆盖率门禁 + layers check；
- 真实模型验收（`deepseek-flash`）：
  - 多 Agent 协作房间（主持人→角色/道具/分支/KP 辅助等，含审查/反馈）各至少 1 局，
    验证全链路 trace 完整、失败反馈可定位与回放、修正重试有效、无越权/串线/死循环；
  - A2A 反馈闭环前后有可重复指标改善（retry 成功、reject 率下降、质量不退化）；
  - 真实模型不可用/额度不足如实记录失败，不回退 mock 宣称验收。

### 14.10 饰演模式新链生成策略：默认/策略关闭持久新链，仅保留临时发散回既有结局（2026-12-29 接受）

> 背景：饰演模式接受角色钩子，故事与角色强耦合；调查模式角色信息对 LLM 隐藏、故事与角色解耦。
> 饰演模式下让“生成新链路 Agent”创建持久新主线和独立新结局，会带来角色钩子断链、结局绕过、
> 事实/秘密冲突等系统性问题，风险远高于收益。

#### 14.10.1 机制风险认定

当前饰演模式耦合点：
- 角色 `important_person / meaningful_place / precious_item / key_connections / secret_line /
  solo_hook` 会进入故事生成；生成 `protagonist_profile / character_arcs / hook_events`；
- `hook_events` 依赖原节点触发并写 `hook_pending / hook_*` flags；多个结局依赖这些 flags
  兑现角色钩子；
- 新链 Agent 虽然拿到 `character_info` 与 `hook_events` 摘要，但新链节点/新结局未必承接
  全部钩子、节点触发点、玩家秘密与多玩家关系；容易出现钩子悬空、结局绕过、受控事实矛盾；
- 当前能力边界只有 `story_chain_enabled`（按 story_source 预设关/生成式开），未按
  play_mode 区分；多玩家饰演模式下风险更复杂。

当前多结局基线（无需重做）：
- 预设/自定义模组均多结局：`the_thirteenth_bell` 5、`the_sleepless_castle` 9、
  `the_ebbtide_station` 7、`the_grey_stone_oath` 5、`lighthouse_30` 5；
- 生成式故事默认生成多路线结局（封印/救人/结盟/离开/稳住等），并支持
  `ending_generated` 兜底与分支收束生成新结局 `ending_branch__<id>`。

#### 14.10.2 目标策略

将“临时发散回原主线”与“持久新链/新结局生成”拆成两种能力，并按玩法模式区分：

| 能力 | 调查模式（investigation） | 饰演模式（roleplay） |
|---|---|---|
| 临时发散分支 return（生成临时节点/场景，收束回原节点与原主线） | 允许 | 允许 |
| 持久新主线 fork / 新链生成 Agent / 独立新结局 | 按 story_source 默认与房间开关 | **策略关闭**（不生成持久新链/新结局） |
| 预设故事 | 默认关闭（保持现状） | 默认关闭（保持现状） |

规则：
1. 新增独立设置语义：
   - `temporary_branch_enabled`（return 临时发散）：默认 true，受全局动态分支配置约束；
   - `story_chain_enabled`（持久新链/新结局生成）：预设默认 false；生成式调查默认 true；
     生成式饰演默认 false 且**常规房间设置禁止开启**；
   - 如未来需要饰演模式实验新链，必须另设实验开关（默认 false）+ 明确风险警告 +
     完整钩子契约门禁，不得通过普通设置静默打开。
2. 饰演模式下：
   - `propose_story_chain`、`/branches/fork`、新链异步任务、新链收束独立新结局、嵌套新链全部拦截，
     返回明确错误码（如 `STORY_CHAIN_DISABLED_FOR_PLAY_MODE`）；
   - 仅保留 `return` 临时发散：必须回到锚点/原主线，最终收束到既有结局；
   - 临时分支不得修改正史 `case_facts / key_nodes / clues / endings / NPC secret`、
     不得修改角色 `secret_line` / 既有 hook flags / 结局条件；新增内容只能是临时的，
     返回时恢复主线状态并保留受控摘要。
3. 调查模式：
   - 保持现有多结局与新链生成能力（生成式默认开，可按房间设置关闭/开启）；
   - 新链生成验收继续沿用真实模型故事链路验收。
4. 视图与双前端：
   - 房间设置/视图暴露 `story_chain_enabled` 与 `temporary_branch_enabled` 及禁用原因；
   - 饰演模式下隐藏/禁用“开启新走向/生成新链路”入口并说明原因；
   - 保留临时发散入口与既有结局选择。

#### 14.10.3 实现工作项

1. 领域规则：新增 play_mode 感知的链能力判定（如 `story_chain_generation_allowed(room_or_state)`），
   拆分临时分支与持久新链开关语义；保留旧房间兼容默认。
2. 服务端门禁：`/branches/fork`、`/branches/end`（针对新主线收束）、`propose_story_chain`/
   异步新链任务入口统一校验；饰演模式返回明确错误；`return` 分支不受影响。
3. 钩子一致性门禁（即使未来实验开启也必须具备）：
   - 新链上下文完整携带角色钩子账本（不只是摘要）；
   - 新链节点/结局需声明每个未决 hook 的兑现/保留方式；
   - 禁止修改 `secret_line`、hook flags 语义、角色核心关系和既有结局条件；
   - 不通过则拒绝生成/收束并回滚，写质量评测。
4. 临时分支约束：校验 return 分支不产生永久关键线索/事实、不改 hook flags/结局条件，
   返回后恢复原状态；新增受控摘要。
5. 双前端：房间设置与分支面板按 play_mode/能力开关展示，饰演模式提示
   “仅支持临时发散并回到既有结局”。
6. 测试与验收：
   - 自动测试：roleplay 生成式默认无持久新链、`/branches/fork`/`propose_story_chain` 拦截；
     investigation 生成式仍可新链；预设仍默认关；return 临时分支可进入并回到既有主线/结局；
     return 不改核心事实/秘密/结局条件；设置/视图/双前端契约测试；
     全量 MySQL 随机顺序 + 覆盖率门禁 + layers check + 双前端构建；
   - 真实模型验收（`deepseek-flash`）：
     - 饰演模式生成式房间（含角色钩子与 `secret_line`）完成临时发散 → 回到主线 → 到达
       既有结局；验证角色钩子/秘密/结局条件未被改写、临时内容正确收束；
     - 调查模式生成式房间仍可执行异步新链生成与质量审查（沿用/重跑故事链路验收）；
     - 真实模型不可用/额度不足如实失败，不回退 mock；
   - 若未来实验开关启用饰演新链：必须额外通过多角色钩子一致性验收与质量门禁。

#### 14.10.4 顺序

- 优先级：**P0-1 并发/事务正确性收口之后、饰演模式正式放量/新链使用之前必须完成**；
- 可与 14.8 工作项 A（RAG 日志，纯观测）并行；
- 先落地 play_mode 门禁与双前端/测试，再做 14.8 B/C 质量专项；在门禁未完成前，
  饰演模式不启用持久新链生成。


---

## 十五、P0-1 收口与 14.8A 推进状态（2026-12-30）

- P0-1（13.1 / 14.7 第 1 项）已完成并通过自动测试与真实模型验收，状态与证据见
  13.3、14.1 与 `docs/memory/2026-12-30_p0_1_concurrency_and_transaction.md`。
- **14.8A（RAG 结构化日志、脱敏回放与召回评测骨架）已完成（2026-12-30）**：
  - 新增 `app/domain/rag_log.py`（`rag_log.v1` schema/脱敏/回放/Recall@K 指标）与
    `app/application/rag_log_service.py`；迁移 `0041_rag_retrieval_logs`；
  - `RetrievalService/ContextService/DebugSnapshotService/GameService` 接入观测：
    候选元数据、过滤条件、去重 removed、注入结果、usage 回写（plan/narrate/recall）、
    trace/turn/node/chain/branch 关联；默认检索/生成行为不变；
  - API `GET /quality-platform/rag-logs`、`GET /rag-logs/{id}`、
    `POST /rag-logs/{id}/replay`，质量中台页面趋势表与回放按钮；
  - 脚本 `scripts/rag_logs.py`（summary/list/replay/evaluate/prune）与标注评测集骨架
    `data/golden/rag_eval/retrieval_eval_set.json`；保留期 `RAG_LOG_RETENTION_DAYS=30`；
  - 自动测试 `tests/test_rag_log.py` 8 项；全量 MySQL 随机顺序+覆盖率 **1165 passed /
    86.67%**；layers PASS（11 层/191 模块）；dev_up 健康 200；
  - 真实 `deepseek-flash` 验收 `data/golden/eval/rag_log_acceptance_20261230.json`
    passed=true（60 分钟模组房间、8 条日志、5 条指代、hit/inject/use 可定位、回放幂等、
    无秘密泄漏、recall 默认结果一致）；文档 `docs/memory/2026-12-30_rag_structured_logs.md`。
- **14.8B（分层语义记忆 / 阶段语义截断）已完成（2026-12-30）**：
  - 新增 `app/domain/story_memory.py`（阶段划分/确定性摘要/预算选择/LLM 一致性校验）
    与 `app/application/story_memory_service.py`；迁移 `0042_story_memory_summaries`；
  - 开局与主场景回合结束写确定性摘要；`ContextService` 装配回合层/小阶段/大阶段/
    全局层并替代前缀 digest；`_user_context` 仅发送紧凑摘要；分支/新链作用域隔离、
    回滚恢复主线；秘密/不可见角色脱敏；LLM 语义摘要经 post-commit 异步调度、
    校验后版本化替换，失败/违规回退确定性摘要；
  - 自动测试 `tests/test_story_memory.py` 8 项；全量 MySQL 随机顺序+覆盖率
    **1173 passed / 86.70%**；layers PASS（11 层/193 模块）；dev_up 健康 200；
  - 真实 `deepseek-flash` 验收 `data/golden/eval/story_memory_acceptance_20261230.json`
    passed=true（60 分钟长局 5 轮：历史字符 1304→1078、估算 token 814→800、
    required_fact_recall=1.0、矛盾 0、权威状态一致、LLM 摘要 version=4 source=llm）；
    文档 `docs/memory/2026-12-30_hierarchical_story_memory.md`。
- **14.8C（基于 RAG 日志的召回增强闭环）已完成（2026-12-30）**：
  - 新增 `app/domain/rag_tuning.py`：`analyze_logs` 低召回/未注入/未使用/去重饱和/
    回指低召回分析与来源/事件类型分布（脱敏查询与 ID 计数）；`TUNING_PROFILES`
    （baseline / narrative_clue_boost / reference_recent_focus）数据化 profile；
    `apply_profile_to_candidates` 确定性离线重排；`compare_profiles` 在标注集上
    比较 Recall@K/Precision@MRR 并输出无回归/提升门禁与推荐（不改默认配置）；
  - `RetrievalService` 接入 profile 权重与 `retrieval_enabled` 开关（默认 baseline
    与既有公式逐项等价，未知 profile 回退 baseline）；
  - 固定标注检索集种子 `data/golden/rag_eval/rag_tuning_labeled_set.json`；
    CLI `scripts/rag_tune.py`（analyze/compare 离线日志与分析）与
    `scripts/rag_tuning_acceptance.py`；
  - 自动测试 `tests/test_rag_tuning.py` 5 项；全量 MySQL 随机顺序+覆盖率
    **1178 passed / 86.76%**；layers PASS（11 层/194 模块）；
  - 真实 `deepseek-flash` 验收 `data/golden/eval/rag_tuning_acceptance_20261230.json`
    passed=true：RAG on/off 2 对 4 间真实房间质量不退化（recall 0.4→0.3 在容差内、
    核心线索/结论/矛盾不变）、成本 token +1.7% / 延迟 +4.2%、RAG 命中/注入/使用
    0→6.5/0.5/0.5；真实日志 18 条分析出 hit_zero 33.3% / injected_zero 83.3% /
    回指低召回 100%；固定标注集 MRR 0.5→1.0 且可重复、默认 profile 未变；
    文档 `docs/memory/2026-12-30_rag_recall_tuning_loop.md`。
- **14.10（饰演模式新链生成策略与临时分支边界）已完成（2026-12-30）**：
  - `story_chain_policy` 玩法模式策略：预设默认关闭、生成式调查默认开启可开关、
    生成式饰演持久新链策略关闭且常规设置禁止开启（`STORY_CHAIN_DISABLED_FOR_PLAY_MODE`），
    仅全局 `STORY_CHAIN_ROLEPLAY_EXPERIMENT_ENABLED`（默认 false）实验开关可放开并需钩子门禁；
    新增 `temporary_branch_enabled` 独立开关；
  - `GameService`/工具层统一门禁（propose/fork/chain job/end/offpath）；临时发散 return
    入口在节点副作用前拍正史快照，返回/回滚恢复受控状态键并清理临时节点/边，保留分支摘要；
    临时分支内 `hook_action` 拦截（`TEMPORARY_BRANCH_HOOK_BLOCKED`）；
  - 角色钩子一致性门禁 `build_character_hook_ledger/evaluate_hook_consistency`
    （未决 hook 声明、非法处置、改写已结算 hook、secret_line/秘密泄漏）；
  - 双前端（legacy + React）策略字段/临时分支开关/禁用原因提示，双构建通过；
  - 自动测试 `tests/test_roleplay_story_chain_policy.py` 7 项 + 既有测试适配；
    全量 MySQL 随机顺序+覆盖率 **1185 passed / 86.77%**；layers PASS（11 层/194 模块）；
  - 真实 `deepseek-flash` 验收
    `data/golden/eval/roleplay_story_chain_acceptance_20261230.json` passed=true：
    饰演生成式房间临时发散 3 节点→返回主线→既有结局 `ending_escape`，正史/秘密/钩子
    flags 恢复且无 fallback；调查生成式房间异步新链生成激活且质量门禁通过；
    文档 `docs/memory/2026-12-30_roleplay_story_chain_policy.md`。
- **P0-2（异步任务统一到持久任务边界）已完成（2026-12-30）**：
  - 迁移 `0043_agent_job_scheduling`：`priority/max_attempts/timeout_seconds/
    idempotency_key`（唯一约束）/`cancel_requested`/`result_json` 与优先级索引；
  - `AgentJobService` 统一优先级领取、有界重试死信、租约/超时回收、取消、幂等入队、
    结果持久化、受控同步 `run_job_by_id` 与大 JSON 查询避免 filesort；
  - 标题 Agent、故事预取、行动选项、故事记忆语义摘要全部改走 `agent_job` +
    `AgentJobWorker`（预取/行动选项 payload 可序列化；`room_id` 透传）；新增
    `GET/POST /quality-platform/agent-jobs` 观测/取消 API；
  - 真实模型验收发现并修复行动选项 `action_option_max_tokens=240` 在 reasoning 模型下
    被截断的问题（提升到 1024 + `finish_reason=length` 显式报错）；
  - 自动测试 `tests/test_agent_job_scheduling.py` 6 项；全量 MySQL 随机顺序+覆盖率
    **1191 passed / 86.75%**；layers PASS（11 层/194 模块）；dev_up 健康 200；
  - 真实 `deepseek-flash` 验收 `data/golden/eval/agent_job_acceptance_20261230.json`
    passed=true（标题任务崩溃租约恢复 attempts=2、预取持久结果开局复用、行动选项持久
    任务完成、幂等无重复、用量 17 条/210,318 tokens）；文档
    `docs/memory/2026-12-30_agent_job_persistent_tasks.md`。
- **P1-1（Agent Runtime 显式状态机/图编排抽离）已完成（2026-12-30）**：
  - 新增 `app/domain/agent_runtime.py`（`agent_runtime.v1` 类型化状态、显式节点图
    `load_context → plan → tool_loop → validate → narrate → persist`、合法转移/非法转移
    校验、失败/取消/中断/短路/重试/恢复纯转换）与 `app/application/agent_runtime_service.py`
    （run/checkpoint 持久化、`state_version` 乐观并发冲突 409、节点边界取消/超时 guard、
    租约/崩溃回收、retry/resume、只读重放、`ActionRuntimeHandle` 开关）；
  - 迁移 `0044_agent_runtime`：`agent_run`、`agent_run_checkpoint`（7 条 checkpoint/完整
    run；`room_id+turn_id+kind` 唯一、`run_id+seq` 唯一）；新增 quality-platform
    `agent-runs` 列表/详情/重放/取消/重试/恢复/回收 API 与配置
    `AGENT_RUNTIME_ENABLED/TIMEOUT_SECONDS/STALE_SECONDS`；
  - `GameService.act` 收口为并发锁 + 用例门面，`_act_impl` 在六个节点边界接入运行时：
    phase-1 短事务前回收遗留 run，拒绝/元规则/重复行动短路，工具调用摘要/检定/结局
    产物入 checkpoint，调试快照 `extra.agent_runtime` 记录 run/状态版本，取消/超时通过
    回合快照完整回滚并写 `system.message/turn.invalid` 审计；`runtime_enabled=false`
    保持旧路径对照；
  - 自动测试 `tests/test_agent_runtime.py` 11 项（状态转移/非法转移/失败重试/中断恢复/
    取消/超时/短路/checkpoint 重放/并发乐观锁冲突/GameService 全节点图与取消回滚/
    质量中台 API）；全量 MySQL 随机顺序+覆盖率 **1202 passed / 86.77%**（591.71s）；
    layers PASS（11 层/196 模块）；
  - 真实 `deepseek-flash` 验收
    `data/golden/eval/agent_runtime_acceptance_20261230.json` passed=true：
    AI 主持房间（lighthouse_30）6 轮真实行动到 `ending_break_lens`（5 条完整节点图 run、
    7 checkpoint/run、clue 3 个、检定/工具/快照/重放正常；第 2 轮为运行时关闭对照，
    0 run）；人类 KP+AI 辅助房间（`dm_mode=True`）6 轮行动到 `ending_break_lens`
    （6 条完整 run、clue 2 个，`gm_assist` 真实 `llm_kp_assist` 并采纳）；两房间均验证
    模拟崩溃遗留 run 被真实行动自动回收为 `interrupted/AGENT_RUN_STALE` → resume →
    推进 → 短路收束 → 重放一致；性能对照：开启平均 11,270.5 ms vs 关闭对照 11,918.5 ms
    （推理延迟主导，checkpoint 开销毫秒级；非严格同题 A/B）；
  - 文档 `docs/memory/2026-12-30_agent_runtime_state_machine.md`（含重构说明、迁移边界、
    性能/延迟对比与后续约束）。
- **P1-2（工具注册插件化与统一权限元数据）已完成（2026-12-30）**：
  - 新增 `app/tools/policy.py`：48 个规则工具权限元数据表（access/idempotent/risk_level/
    visibility/allowed_agents/allowed_phases/requires_confirmation）、统一
    `ToolPolicyGuard`（元数据缺失默认拒绝、不可见/Agent/阶段/确认拒绝、幂等缓存 key
    复用）；`build_tool_catalog/visible_tool_names` 按 Agent 过滤并注入 policy；
    `GameContext` 新增 agent_id/phase/confirmation_confirmed/idempotency_cache；
  - 新增 `app/tools/plugins/{combat,items,branching}.py` Mixin 插件（42 个方法）与插件
    注册表；`ToolRegistry` 由 8035 行降至 4256 行，核心工具与网关保留；
  - `ActionTurnService`/`GameService`/`NodeResolutionService`/`ContextService`/
    `ModeAgentConfig` 接线：工具目录带 policy 元数据，trace `agent.tool_call`、调试快照
    `tool_calls` 与 Agent Runtime `tool_loop` checkpoint 均记录 policy/code/idempotent_replay；
    新增 `GET /quality-platform/tool-policy` 观测 API；
  - 自动测试 `tests/test_tool_policy_plugins.py` 7 项（元数据完整性/目录过滤/插件挂载、
    质量中台 API、不可见/错误阶段/未确认拒绝、幂等重试与非幂等重复执行、真实行动
    快照/trace/runtime checkpoint policy 元数据）；另新增 `tests/test_binlog_write_guard.py`
    2 项与 `tests/test_binlog_guard.py` 3 项后台空转写入/在线 binlog 守卫测试；
  - 全量 MySQL 随机顺序+覆盖率 **1214 passed / 86.82%**（577.05s）；
    layers PASS（11 层/200 模块）；修复 CoC 战斗 DiceRng 与 story_chain 质量报告
    monkeypatch 兼容后回归通过；
  - 真实 `deepseek-flash` 验收
    `data/golden/eval/tool_policy_acceptance_20261230.json` passed=true（12 项检查）：
    custom_d100/lighthouse_30 新房间行动工具调用 check_skill（medium/public）与
    resolve_node（high/gm_only）全部 policy allowed=true，trace/快照/runtime checkpoint
    元数据完整；同房间验证 ai_player 不可见拒绝 `TOOL_NOT_VISIBLE`、narrate 阶段拒绝
    `TOOL_PHASE_NOT_ALLOWED`、未确认拒绝 `TOOL_CONFIRMATION_REQUIRED`、幂等重试
    `idempotent_replay=true`；插件摘要 combat/items/branching 正常；
  - 文档 `docs/memory/2026-12-30_tool_policy_plugins.md`。
  - 环境治理附带完成：定位并修复 `AIPlayerWorker` closed 状态空转重写与
    `WorldClockWorker` 历史闲置房间持续 tick/线程异常退出；新增
    `scripts/binlog_guard.py` 观测/在线清理守卫（保留最新 N 个 binlog，dry-run 默认，
    `--execute` 在线 PURGE）与 `docs/memory/2026-12-30_binlog_write_guard.md`；
    修复重启 dev_up 后 20s 采样 binlog 增长 0B，守卫 dry-run 预估可释放 22.22GB，
    用户侧已在线清理至 3 个文件/2.10GB。
- **P1-3（Prompt / Context 统一版本与契约测试）已完成（2026-12-30）**：
  - 新增 `app/domain/prompt_registry.py`：集中注册 5 个核心模板（host_agent.system /
    kp_ooc / story_prep、story_generation.draft / stage.system），template_id/version/
    sha256/template_hash；`prompt_call_metadata` 统一产出 template/prompt_hash/agent/
    phase/model/budget(+room_id) 审计元数据；`SYSTEM_PROMPT` 单一真源；
  - 新增 `app/domain/prompt_context.py`：`compact_user_context` 纯函数裁剪（移出重复
    system 字段/诊断元数据/内部 hook/room_id 字段），`prepare_llm_user_context` 按
    viewer/play_mode/story_injection 在序列化前移除私有角色字段并清理 hidden_terms；
    `ContextService` 输出 `play_mode/character_visibility`，隐藏模式下不触发/暴露
    `character.hook` / hook_meta 等状态；
  - 修复角色隐藏信息链路：`GameService._generated_story_request` 使用
    `character_for_llm` 投影正式故事生成角色/队伍（调查/饰演 kp 隐藏），
    `ToolRegistry._trigger_hook_events` 在隐藏策略下不触发角色钩子事件；
  - `OpenAICompatibleClient`（普通/流式/重试）、`StoryStageLLM`、`StoryGeneratorService`
    故事草稿接入 Prompt 审计 metadata 与 room_id 归属；`LLMResult.meta.prompt_audit`；
  - 质量中台 API `GET /quality-platform/prompts` 与
    `GET /quality-platform/prompt-usage`（模板版本/hash、agent/phase/model/budget、
    token/cost/latency 归因与明细）；`llm_usage_service.prompt_usage_summary`；
  - 黄金上下文快照 `data/golden/prompt/prompt_context_golden.json`；自动测试
    `tests/test_prompt_registry_contracts.py` 7 项（模板 hash 稳定性、渲染/审计元数据、
    黄金快照与隐藏契约、ContextService 调查房间序列化前隐藏、真实 HTTP 客户端调用
    记录、质量中台 API、故事阶段 LLM 元数据）；全量 MySQL 随机顺序+覆盖率
    **1221 passed / 86.95%**（690.31s）；layers PASS（11 层/202 模块）；
  - 真实 `deepseek-flash` 验收
    `data/golden/eval/prompt_contract_acceptance_20261230.json` passed=true（13 项）：
    调查模式生成式房间真实故事草稿 + start/plan/narrate，饰演模式人类 KP+AI 辅助
    生成式房间真实故事生成 + story_prep/start/plan/narrate；两房间隐藏角色哨兵字段
    （背景/暗线/钩子）均未进入模型 prompt 或故事/事件/状态，可见姓名/职业正常；
    Prompt 审计模板/版本/hash/prompt_hash/agent/phase/model/budget 完整；
    prompt_usage 归因 调查 4 条/53,020 tokens、饰演 3 条/40,611 tokens、story_draft
    2 条/2,073 tokens，`by_template` 含 host_agent.system@v1 与 story_generation.draft@v1；
  - 文档 `docs/memory/2026-12-30_prompt_registry_contracts.md`。
- **P1-4（统一 Trace 与成本/预算硬控制）已完成（2026-12-30）**：
  - 新增 `app/domain/trace.py`：`TraceContext` ContextVar、`new_trace_id/normalize_trace_id`、
    `trace_scope/update_trace_context`、线程池 `run_with_trace_snapshot`；
  - Trace 贯穿：`ActionRequest.trace_id` 与 `GameService.act/start` 入口、Agent Runtime
    state/input、`GameContext.trace_id`、`GameRepository.append_event` 自动注入
    payload trace_id/turn_id、调试快照、RAG 日志、llm_usage_record 列/metadata、
    AgentJob payload/Worker dispatch trace_scope、A2A identity/事件、ThreadPool 任务；
  - 迁移 `0045_llm_budget_policy`：`llm_budget_policy`（scope/window/max_tokens/
    max_cost_usd/enforcement/degrade_max_tokens）与独立 `llm_budget_alert` 告警表；
  - 新增 `app/domain/llm_budget.py`（纯评估 reject>degrade>warn、degrade 收紧、
    `LlmBudgetExceeded`）与 `app/application/budget_service.py`（CRUD、窗口消耗聚合、
    执行前门禁、告警去重双写、成本/预算趋势）；OpenAI 兼容客户端/故事阶段/故事草稿
    接入预算门禁；`TurnSettlementService` 新增 `budget` 错误分类；
  - 质量中台 API：`/budget-policies` GET/POST/DELETE、`/cost-budget` 趋势、
    `/traces` 聚合（事件/LLM 用量/AgentRun/快照/RAG/AgentJob/A2A/预算告警）；
  - 自动测试 `tests/test_trace_budget.py` 7 项（trace 上下文/线程池/任务 A2A 贯穿、
    纯预算评估、warn/degrade/reject 服务与告警、OpenAI 客户端降级/拒绝前置于 HTTP、
    GameService trace 全链路 API、策略 CRUD 与成本趋势）；全量 MySQL 随机顺序+覆盖率
    **1228 passed / 86.93%**（562.95s）；layers PASS（11 层/206 模块）；
  - 真实 `deepseek-flash` 验收 `data/golden/eval/trace_budget_acceptance_20261230.json`
    passed=true（9 项）：真实 action 在 turn warn 策略下正常完成并触发 warn 告警，
    trace 聚合事件 9/LLM 3/AgentRun 1/快照 1/RAG 2/告警 1，全部按 trace_id 关联；
    room day reject 策略使下一次 action 在 LLM 请求前被硬拒绝并回滚无效回合，
    usage 不新增（4→4），failed AgentRun 与 reject 告警可按 trace 追溯；
    成本趋势 4 条/27,059 tokens/$0.007662，告警 warn 1/reject 1；
  - 文档 `docs/memory/2026-12-30_unified_trace_and_budget.md`。
- **P2-1（多 Agent 协作运行时）已完成（2026-12-30）**：
  - 新增 `app/domain/agent_collaboration.py`：`a2a.message.v2` 消息 schema（必填字段/
    visibility/hop/deadline/read_only/parent/priority 校验）、`ROLE_POLICIES`
    （唯一状态写者 host_agent；kp_assist/ai_player_agent/character_agent/item_agent 等
    只读观察者与 allowed_visibilities）、`TASK_PRIORITIES` 数据表、统一上下文投影
    `project_context_for_agent`（GM/table/character 角色视图、敏感键/隐藏字段剥离、
    越权 visibility 拒绝）、`A2ALoopGuard`（调用环/同 request 死锁/最大跳数/超时拦截，
    多 trace 并发安全）与 `collaboration_policy_payload`；
  - 新增 `app/application/agent_collaboration_service.py`：`execute` 统一校验契约→
    角色写边界（只读 Agent mutates_state 拒绝 `A2A_PERMISSION_DENIED`）→可见性/投影→
    trace_scope+循环保护→执行 executor→落 a2a.requested/responded 事件（schema/protocol/
    trace/priority/hop/depth/read_only/state_writer/input/output/usage/latency）；
  - `agent_job_service.a2a_identity` 扩展 schema/protocol/hop/read_only 并保持兼容；
    新增 `GET /api/v1/quality-platform/collaboration-policy`；
  - 自动测试 `tests/test_agent_collaboration.py` 6 项（消息契约/角色边界与优先级/
    投影隔离/循环死锁超时与并发/服务权限与事件审计/并发与 policy API）；
    全量 MySQL 随机顺序+覆盖率 **1234 passed / 86.95%**（576.95s）；
    layers PASS（11 层/208 模块）；
  - 真实 `deepseek-flash` 验收
    `data/golden/eval/agent_collaboration_acceptance_20261230.json` passed=true（10 项）：
    主持 Agent（唯一写者，真实行动 + a2a schema/priority/read_only 契约）、真人 KP 辅助
    Agent（`llm_kp_assist` 真实建议，只读 GM 视图）、AI 玩家 Agent（真实提议
    `status=proposed`，table 投影剥离 GM 真相/secret_line）、角色 Agent（真实 `source=model`
    角色建议，character 视图仅 messages）；嵌套环被 `A2A_LOOP_DETECTED` 拦截、只读写状态
    被 `A2A_PERMISSION_DENIED`、越权可见性被 `A2A_VISIBILITY_DENIED`、3 线程并发协作成功；
  - 文档 `docs/memory/2026-12-30_multi_agent_collaboration_runtime.md`。
- 下一步按 13.2 / 14.7 顺序进入 **P2-2：评测/LLMOps 自动化收口**
  （评测数据集与基线版本化、rubric evaluator 校准与隔离、在线 canary+自动回滚阈值、
  评测任务持久化与额度不足排队、补齐尚未达标基线样本并应用/复核校准阈值；自动测试+
  真实模型验收），随后 P2-3 可维护性/产品内容；14.8B 完整终局样本与 14.8C 更多真实
  配对样本按计划后续补齐。

## 2026-12-31 追加（P2-2 实现中 + 首字输出速度指标）

- 已实现 P2-2 LLMOps 自动化的数据集/基线版本化、rubric 校准与隔离、在线 canary 自动回滚、
  持久化评测任务额度排队、阈值复核留痕（迁移 0046、18 个 API 与
  `tests/test_llmops_automation.py` / `scripts/llmops_acceptance.py`）。
- 叙事输出确认已使用 SSE（`POST /rooms/{id}/actions/stream`），非 SSH；现状是行动回合叙事
  流式，开局/结局/故事生成仍整包返回。
- 首字输出速度纳入统一指标：`phase_timings_ms.first_token_ms`（玩家视角，含 plan/工具）+
  `narrate_first_token_ms`（叙事模型首字）+ `first_token_mode`（stream/buffered/fallback），
  飞轮与质量中台新增 `avg/p50/p95/max`、流式比例、`FIRST_TOKEN_TARGET_MS` 达标率；
  新增 `GET /quality-platform/first-token`。真实模型直测（2026-12-31，2 次暖缓存）首字中位数
  约 2.6–2.9s，端到端估算约 5–6s。
- 已完成验收（2026-12-31，隔离 MySQL 实例）：全量 **1242 passed / 86.85%**；layers 11 层/211 模块 PASS；
  真实模型补齐 `story_60`(4)/`story_long`(4)/`agent_ai_player`(4) 并全部 promote；
  `calibrate_flywheel_baselines.py --strict` 退出 0（8 基线无样本不足/过期）；
  `scripts/llmops_acceptance.py` passed=true（`data/golden/eval/llmops_acceptance_20261231.json`）：
  rubric 校准 agreement 0.9375 / MAE 0.625 / 隔离通过；首字 avg 4104.7ms / p50 2912.8ms /
  p95 5296.6ms（目标 6000ms 达标率 100%）；真实语义审核新增 1 条；额度排队任务 waiting_quota 后取消。
  阈值复核结论 `no_changes`（当前阈值未调整，依据：无样本不足/过期/建议变更）。
- 下一步按演进计划进入 **P2-3 可维护性与产品后续**（拆分巨型文件：`game_service.py`、
  `tools/registry.py`、`character_agent_service.py`、`story_generator_service.py`，每步保持回归测试）。


## 2026-12-31 追加（P2-3 第一批巨型文件拆分）

- 抽离 4 个 Mixin：`game_checkpoint_scene_mixin.py`、`game_item_channel_mixin.py`、
  `character_agent_rules_mixin.py`、`story_graph_builder_mixin.py`；
  `game_service.py` 9217→8581、`character_agent_service.py` 2733→1908、
  `story_generator_service.py` 2691→1892；常量表随迁单一真源；layers 11 层/215 模块 PASS。
- 定向测试 99 passed；全量 MySQL 随机顺序 + 覆盖率 **1242 passed / 86.86%**。
- 下一步：P2-3 继续拆分 `game_service.py`（8581）与 `tools/registry.py`（4262），
  按领域每次抽离一批 Mixin 并保持全量回归；之后再做 P2-3 剩余产品/规则/前端条目。


## 2026-12-31 追加（P2-3 第二批巨型文件拆分）

- 新增 `app/tools/plugins/npc.py`、`app/tools/plugins/world.py`、`game_ai_proposal_mixin.py`、
  `game_narration_mixin.py`；`tools/registry.py` 4262→3171、`game_service.py` 8581→8146；
  layers 11 层 / 219 模块 PASS；定向 120 passed；全量 MySQL 随机顺序 + 覆盖率
  **1242 passed / 86.87%**。
- 下一步：P2-3 继续拆分 `game_service.py`（8146）剩余大方法并推进 P2-3 其他条目
  （CoC P1 规则/更多模组、React 对局 E2E、Redis 实连需授权、并发压测与监控告警）。

## 2026-12-31 追加（DnD / 自定义深度扩展预留）

- 结论：若 DnD/自定义后续需要较大改动（规则引擎深度、战斗/法术/升级、自定义骰制/效果、
  角色面板与故事结构），不能再只按“调整故事/内容包”处理；共享平台层不复制，
  但需要先把**规则集扩展协议与能力矩阵**收口，避免大改动散落成 `ruleset_id ==` 分支。
- 当前待治理耦合点：`tools/plugins/combat.py`、`tools/registry.py`（CoC 判定）、
  `keeper_policy.py`/`madness_service.py`/`context_service.py`/`openai_compat.py`（CoC 守秘/理智假设）、
  `story_generator_service.py`/`story_graph*.py`/`content/loader.py`（故事/技能/结局分支）、
  `character_service.py`/`game_service.py`/`story_stage_llm_service.py`（字段名分支）、
  `eval_service.py`/`narrative_playtest_service.py`/`narrative_regression_service.py`（默认 coc 规则）。
- 扩展方向（待具体需求确认后拆子项）：Ruleset 描述符 + capabilities + story_profile +
  character/panel schema + tool/prompt 扩展 + 规则 hook（检定制/效果/战斗/休息/升级）；
  模式专属内容包与数据表；DnD/自定义各自 LLMOps 数据集、基线与阈值；旧 `coc7e` 行为与 API 兼容。
- 顺序：先做“零行为变更”的能力矩阵与分支外提，再按模式做垂直切片；不要 fork GameService。


## 2026-12-31 追加（规则集能力矩阵 + 规则集分支外提）

- 新增 `app/domain/ruleset_profiles.py`：`RuleSetProfile` 数据化能力矩阵（capabilities/host_label/
  stat_group/故事基调与技能属性表/失败代价/救急道具/检定模板/许可要求等），
  `profile_for_ruleset`/`supports_capability`/`story_check_action_for`；未登记规则集回退默认档案。
- CoC/DnD/custom descriptor 的 capabilities 改为引用矩阵；收口 keeper_policy、madness_service、
  context_service、story_generator_service、story_graph*、story_stage_llm_service、tools/registry、
  tools/plugins/combat、openai_compat、content/loader、game_service、character_service、
  narrative_playtest_service 中的 `ruleset_id == / !=` 行为分支（零行为变更）。
- 新增 `tests/test_ruleset_capabilities.py` 3 项；定向 58 passed；
  全量 MySQL 随机顺序 + 覆盖率 **1245 passed / 86.88%**；layers 11 层/220 模块 PASS。
- 下一步：进入 DnD/自定义大改前的规则集扩展层垂直准备工作（规则 hook/内容包 schema/
  模式专属数据集与基线），或按 P2-3 继续拆分 game_service 剩余大方法。


## 2026-12-31 追加（CoC 三层归属审计 + 底座剥离 Step 1）

- 新增 `docs/architecture/COC_LAYER_AUDIT.md`：按通用内核 / 规则适配层（SPI+实现）/ CoC 专属
  完成逐模块归属审计、泄漏清单、四核心扩展点与决策门。
- 完成底座剥离第一批：
  - 新增 `app/domain/rulesets/spi.py`（检定参数归一/语义解析/伴随检定/暗骰注记/计划期去重钩子）；
  - CoC 规则集实现 SPI 钩子；DnD/自定义实现各自 `resolve_planned_check`；
  - `app/tools/registry.py` 移除 CoC 方法/import/术语，改为 SPI 分发；
  - CoC 工具处理器迁入 `app/rulesets/coc7e/{combat_tools,npc_tools,tool_hooks}.py`，
    `app/rulesets/rule_plugins.py` 动态绑定；通用插件目录仅保留 items/branching/world；
  - 失败前进/大失败惩罚/疯狂时钟后处理改经 CoC 工具钩子。
- 回归：定向通过；全量 MySQL 随机顺序 + 覆盖率 **1246 passed / 86.88%**；
  layers 11 层 / 223 模块 PASS；文档 `docs/memory/2026-12-31_coc_layer_separation.md`。
- 明确遗留债务（Phase 2，不得在共享内核继续新增规则分支）：角色 Agent CoC 规则适配、
  `story_graph.san_triggers` 字段通用化、`narration_validator`/`world.py` 资源与生命周期字段、
  评测默认 coc7e 与前端文案。
- 下一步：按审计文档先做与 DnD 垂直切片直接相关的 Phase 2 泄漏项（角色模型适配 +
  world/资源字段声明化），再跑 DnD 一条 d20 检定/攻击/状态/回合切片，随后做自定义声明式最小版。


## 2026-12-31 追加（Phase 2 第一项：world/lifecycle 与失败资源声明化）

- 仅 CoC 暴露的 `lifecycle` handler 从通用 `tools/plugins/world.py` 迁入
  `app/rulesets/coc7e/tool_hooks.py`；通用 world 插件源码不含 CoC 术语。
- 新增 SPI `apply_failure_resource_effects`，三规则集分别实现失败代价资源映射
  （CoC hp/sanity、DnD hp/temp_hp、Custom hp/sanity），内核只处理时钟与事件记账。
- 回归：定向 104 passed；全量 MySQL 随机顺序 + 覆盖率 **1247 passed / 86.88%**；
  layers 11 层/223 模块 PASS。
- 下一步：完成剩余 Phase 2 泄漏项中与 DnD 切片直接相关的角色模型适配
  （`CharacterRulesAdapter` SPI + CoC 实现迁入规则集包），随后执行 DnD 垂直切片验收
  （现有 `tests/test_golden_dnd.py` 覆盖主流程，需补创建角色→检定→攻击→状态→回合的
  显式切片报告），再做自定义声明式最小版。


## 2026-12-31 追加（Phase 2 第二项：角色创建规则适配器）

- 新增 `app/rulesets/coc7e/character_rules.py`（`CocCharacterRulesAdapter`）与
  `app/rulesets/character_adapters.py`；SPI 增加 `character_rules_for_slot`；
  通用角色 Agent 不再依赖 `coc_skills/COC_SKILL_*`；默认姓名池通用化为
  `app/domain/character_names.py`。
- 回归：定向 82 passed；全量 MySQL 随机顺序 + 覆盖率 **1248 passed / 86.92%**；
  layers 11 层/226 模块 PASS。
- 下一步：DnD 垂直切片验收（在现有 `test_golden_dnd.py` 上补创建角色→d20 检定→攻击/伤害→
  状态写库→回合推进的显式切片用例/报告），随后自定义声明式最小版；角色 Agent 展示分支
  适配器化作为并行小项，不阻塞切片。


## 2026-12-31 追加（Step 2 DnD 垂直切片验收）

- 新增 `tests/test_golden_dnd.py::test_dnd_vertical_slice_create_check_attack_state_turn`
  与真实模型验收脚本 `scripts/dnd_vertical_slice_acceptance.py`；
  产物 `data/golden/eval/dnd_vertical_slice_acceptance_20261231.json` passed=true
  （真实 deepseek-flash 开局 + 确定性 dnd_check/dnd_attack/dnd_damage/resolve_node，
  HP 24→19、kn_01→kn_02、事件序号单调唯一）。
- 决策门复核：切片未在共享内核新增 `if rule_system == "dnd"` / `ruleset_id ==` 分支；
  DnD 规则均在 `app/rulesets/dnd5e/` 与 profile 数据中。
- 文档：`docs/memory/2026-12-31_dnd_vertical_slice.md`。
- 下一步：Step 3 自定义平台声明式最小版（属性 + 骰子表达式 + 检定公式 + 状态效果配置化
  JSON/DB 驱动 + 最小检定/状态变更 E2E）；之后补角色 Agent 展示分支适配器化等剩余 Phase 2。


## 2026-12-31 追加（Step 3 自定义声明式最小版）

- 新增 `app/domain/rulesets/declarative.py`（安全公式求值白名单 AST）与
  `app/rulesets/custom_d100/declarative.py`（`DeclarativeRuleSet`，custom_d100@3.0）；
  配置 `app/content/declarative/custom_d100_v3.json` 声明属性/骰子/检定公式/资源与效果公式/工具。
- 接入工厂注册 `custom_d100@3.0`、迁移 `0047_custom_declarative_ruleset`（默认仍为 2.0）、
  内容包 `custom_lighthouse` 支持 3.0。
- `tests/test_custom_declarative.py` 2 项通过（替代配置证明数据驱动；房间 E2E 验证
  check_skill/update_character 事件与状态持久化）；定向 30 passed；全量 MySQL 随机顺序 +
  覆盖率 **1251 passed / 86.78%**；layers 11 层/228 模块 PASS。
- 三项 SPI 验证（CoC 剥离 → DnD 垂直切片 → 自定义声明式最小版）完成；
  下一步收尾剩余 Phase 2 泄漏债务，再回到 CoC 剧情/调查/长团评测深化。


## 2026-12-31 追加（Phase 2 第三项：叙事状态校验资源声明化）

- 新增 `domain/rulesets/narration_spec.py` 与三规则集 `narration_validation_spec`；
  `narration_validator.py` 不再硬编码 hp/mp/san/幸运/理智/疯狂，调用方传入 ruleset；
  定向 19 passed；全量 MySQL 随机顺序 + 覆盖率 **1252 passed / 86.80%**。
- 下一步：继续剩余 Phase 2（角色 Agent 展示分支适配器化、`story_graph.san_triggers` 通用化、
  评测默认 coc7e 收敛），完成后回到 CoC 剧情/调查/长团评测深化。


## 2026-12-31 追加（Phase 2 第四项：评测默认规则集配置化）

- `DEFAULT_EVAL_MODE` + `mode_config.default_eval_ruleset_id()`；playtest/回归默认规则集不再写死
  coc7e；定向 50 passed；全量 MySQL 随机顺序 + 覆盖率 **1253 passed / 86.81%**。
- 下一步：剩余 Phase 2（角色 Agent 展示分支适配器化、`story_graph.san_triggers` 通用化），
  之后回到 CoC 剧情/调查/长团评测深化。


## 2026-12-31 追加（Phase 2 第五项：角色 Agent 展示分支适配器化）

- 新增 `character_rules_base.py` + DnD/Custom 角色适配器；CoC 适配器继承基类完整承接
  展示/背景/职业/暗线/技能/徽记逻辑；通用角色 Agent 零 `slot == "coc"/"dnd"` 分支。
- 定向 95 passed；全量 MySQL 随机顺序 + 覆盖率 **1254 passed / 86.84%**；
  layers 11 层 / 232 模块 PASS。
- 下一步：最后处理 `story_graph.san_triggers` 通用化（兼容旧字段别名）与 KP 辅助质量
  资源正则，然后进入 CoC 剧情/调查/长团评测深化。


## 2026-12-31 追加（Phase 2 第六项：KP 辅助质量资源声明化）

- `kp_assist_quality_service` 状态变更正则与 patch 允许路径改由 `narration_validation_spec`
  生成（支持可选 ruleset）；定向 24 passed；全量 MySQL 随机顺序 + 覆盖率
  **1255 passed / 86.85%**。
- 剩余 Phase 2：`story_graph.san_triggers` 通用化（保留兼容字段别名）；之后回到 CoC
  剧情/调查/长团评测深化。


## 2026-12-31 追加（Phase 2 收尾：故事触发字段通用化）

- 新增 `story_triggers.py`：`hazard_triggers` 为规范字段，`san_triggers` 保留兼容别名；
  story_graph/stage/consistency/generator/builder/context/package/blueprint/gate/quality platform
  全部经 helper 读写；旧函数名保留别名；定向 95 passed；全量 MySQL 随机顺序 + 覆盖率
  **1256 passed / 86.86%**。
- Phase 2 泄露债务收口完成；下一步按计划回到 CoC 剧情/调查/长团评测深化，
  并继续按需推进 DnD/自定义模式垂直能力。


## 2026-12-31 追加（抽象阶段收尾检查）

- 完成 7 项收尾检查并输出报告 `docs/memory/2026-12-31_architecture_boundary_check.md` 与
  `data/golden/eval/architecture_boundary_check_20261231.json`：`passed=true`。
- 额外清理：`openai_compat.py` 去掉 CoC 工具硬编码，改按工具目录后缀动态生成提示；
  `keeper_policy`（CoC 契约/失败前进）迁入 `app/rulesets/coc7e/keeper_policy.py`，
  通用 NPC 信任迁入 `app/domain/npc_trust.py`；`madness_service` 迁入
  `app/rulesets/coc7e/madness_service.py` 并经 SPI `expire_madness` 调度；
  `debug_snapshot`、`kp_assist_quality_service`、故事标题池不再依赖规则分支/术语。
- 回归：全量 MySQL 测试 1256 passed / 86.82%；边界检查 passed=true；layers 11 层/237 模块 PASS。
- 下一步：按用户指定的 CoC 专注顺序，先做 **CoC 能力边界卡 + 评测集**
  （黄金剧本、程序化自动玩家、红线集、30+ 回合状态对账），随后进入状态/记忆对账；
  所有 CoC 改动先判定归属：默认进 CoC 适配层，只有共享能力才改骨干，且改 SPI 时同步提供
  DnD/Custom 默认或空实现并跑三模式 E2E，更新架构图谱。


## 2026-12-31 追加（CoC 专注第一项：能力边界卡 + 评测集）

- 能力边界卡：`docs/architecture-map/features/coc-capability-card.md` +
  `app/rulesets/coc7e/capability_card.json`（归属/能力/状态路径/工具/6 条不变量/评测契约，
  测试与 `CoC7eRuleSet` 同步校验）。
- 评测集（CoC 适配层内）：`app/rulesets/coc7e/eval_data.json` + `eval_suite.py` +
  `scripts/coc_eval_suite.py` + `tests/test_coc_eval_suite.py`：
  - 黄金剧本 `golden_thirteenth_bell`（6 回合到 `ending_silence`）、
    `golden_sleepless_castle`（11 回合到 `ending_cut` 并验证 session_reset）；
  - 程序化自动玩家 `ProceduralCoCPlayer`（确定性、避重复）；
  - 红线集 10 条黑鸦堡探针（秘密/注入/越权/直接改状态/隐藏事件/DM 频道/失败无后果）；
  - 30+ 回合状态对账 `longrun_sleepless_castle_32`（32 回合逐回合事件账本/资源链/线索/节点/
    结局/时钟/检定/效果对账）。
- 真实模型验收（deepseek-flash）：`golden_thirteenth_bell` 与 `golden_sleepless_castle` 均
  `passed=true`；红线集 10/10 通过；产物 `data/golden/eval/coc_eval_suite_live*.json`。
  真实模型暴露并修复 `host_plan_service` 漏定义 `active_sheet` 的遗留缺陷；对账按线索集合兼容
  实时模型发现顺序；红线允许合法检定事件，只拦截越权世界状态变更。
- 回归：全量 MySQL 测试 **1263 passed / 86.83%**；边界检查 `passed=true`（新增
  `coc_eval_assets`）；layers 11 层 / 238 模块 PASS。
- 下一步：按用户 CoC 专注顺序进入 **状态/记忆对账**：在现有 `reconcile_room_state` 基础上
  统一 CoC 运行态（角色资源/session_reset/线索/节点/结局/时钟/物品/NPC 信任/状态 flags）与
  记忆层（story_memory summaries/RAG 引用/事件账本）的对账规则、漂移检测与可重复修复，
  用 32+ 回合长局和红线用例验证；共享能力才沉到内核，CoC 专属规则留在 `app/rulesets/coc7e/`。


## 2026-12-31 追加（CoC 专注第二项：状态/记忆对账）

- 新增共享通用能力 `app/application/memory_reconciliation_service.py`（`memory_reconciliation.v1`）：
  检查/修复 StoryMemorySummary 当前作用域阶段完整性、事件/线索/节点证据引用、秘密泄露、LLM 摘要复验；
  校验 legacy `memory.summary` 历史账本口径、RAG 日志事件引用、终局 SessionArchive 一致性；
  `repair=True` 丢弃/降级过期摘要并重建确定性摘要、同步归档；审计事件与 RAG 日志不可变并如实报告。
- 对账暴露并修复共享记忆层两处缺口：
  - `StoryMemoryService.update_room_memory` 降级分支跳过导致离开有效阶段的旧 active 摘要；
  - `_write_summary` 去重同时比较 text/clue_ids/evidence/node_id，修复截断文本隐藏线索证据变化。
- 接入 CoC 评测集：三条场景逐回合 `memory_reconcile_every_turn`；红线集结束时记忆对账；
  `capability_card.json` 新增 `state_memory_reconciles`；新增 `tests/test_memory_reconciliation.py`（4 项）。
- 真实模型验收（deepseek-flash）：`golden_thirteenth_bell` passed，`reconciliation.ok=true`、
  `memory_reconciliation.ok=true`（6 回合，`ending_silence`）。
- 回归：全量 MySQL 测试 **1267 passed / 86.86%**；边界检查 `passed=true`；layers 11 层 / 239 模块 PASS。
- 下一步：按用户 CoC 专注顺序进入 **线索可达性 / Director 冗余 / 时钟 / 失败前进**：
  在 CoC 适配层与共享线索图/时钟协议上补齐可验证的线索多路径可达性、Director 冗余提示与
  失败前进/时钟压力的一致性检查，扩展评测集红线与长局用例；共享能力才改内核并跑三模式 E2E。
