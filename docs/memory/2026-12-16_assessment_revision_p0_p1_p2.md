# 故事 Agent 评估修订清单落地与路线（2026-12-16）

> 依据：用户对四问评估回答提出的 P0/P1/P2 修订清单。  
> 原则：只固化通用 Agent 能力，不针对单个故事/单局调优；验收使用新房间；规则/事实/状态由确定性层裁决，LLM 只提议与叙事；本轮不包含任何 `git push`。

## 一、P0：本轮已落地

### P0-1 阶段 C 多人房间 party 注入策略

**策略（唯一口径）**：

1. **阶段 A（建房 draft）**：只有房主角色卡可用，draft 以房主卡启动；后续玩家 join 后不靠 draft 固定故事。
2. **阶段 C（start finalize 正式生成）**：收集房间内**全部玩家**当前 `active_sheet`，按席位顺序组装 `party_sheets`：
   - 第一玩家完整卡仍作为 `character` 主锚点（兼容单人流程与规则检定）；
   - 所有玩家卡通过 `party` 参数进入 `StoryGeneratorService.generate` / `generate_layered_story`；
   - `premise` 写入“同行调查者”摘要（角色名、背景、钩子）；
   - `case_facts`（subject/place/item）按玩家顺序取第一个非空钩子，主玩家缺失时由其他玩家补位；
   - `worldbook` 为所有玩家去重生成钩子条目；
   - run_sheet 保存 `party_members` 供验收/上下文追溯；
   - 分层 LLM 的请求 payload 增加 `party`，不再只把第一玩家信息塞进 prompt。
3. **不改变**运行期单角色回合行动与暗线隔离：每个行动仍读取当前行动者角色卡与私密频道，party 注入只解决“开局生成只看到第一玩家”的问题。

**代码**：`app/application/game_service.py`（`_finalize_generated_story`）、`app/application/story_generator_service.py`（`party` 归一、`_normalize_party`、`_party_summary`、`_case_facts`、worldbook 循环）、`app/application/story_stage_llm_service.py`（prompt payload `party`）。

**回归**：`tests/test_p0_revision_batch.py::test_multiplayer_party_injected_at_generation_and_finalize`（生成器级 + 房间 join/start finalize 级）。

### P0-2 生成式故事强制生成内部 `gm_truth`

**实现**：

- 新增 `app/domain/story_truth.py`：
  - `build_gm_truth(case_facts, ...)` 生成 KP 内部真相文本（含时间/人物/地点/物品/动机/因果/可交叉物证/禁止提前公开边界），内容从结构化事实派生，不写死具体故事；
  - `validate_clues_against_gm_truth(run_sheet)` 检查每条线索是否锚定到同一组事实，输出 `gm_truth_present`、`anchor_rate`、`unanchored_clue_ids`。
- 确定性生成：`StoryGeneratorService.generate` 始终写入 `gm_truth`、`gm_truth_validation`；NPC `secret` / `knowledge` 从同一真相派生并带 `truth_ref=gm_generated_truth`；结论同样带 `truth_ref`。
- 分层 LLM：`STAGE_ALLOWED_FIELDS["outline"]` 与 `OUTLINE_KEYS` 纳入 `gm_truth`；outline 指令要求生成与 `case_facts`/线索/NPC/结局一致的内部真相；模型漏写时 `normalize_generated_outline` 自动用 `case_facts` 构造，不允许空值进入运行期。
- 结局条件：生成式 `ending_true` 改为 `{"all": ["clues>=N", "flag:knows_generated_source"]}`，`truth_ref=gm_generated_truth`；真结局不再只凭线索数量，必须形成由真相结论解锁的旗标。
- 上下文：`gm_truth` 只进入 GM `story_bible.gm_truth`，仍列入 `forbidden_reveals`，不会直接公开给玩家。

**回归**：`test_generated_story_forces_gm_truth_and_truth_gated_ending`、`test_layered_outline_accepts_model_truth_and_fills_missing_truth`。

### P0-3 线索来源元数据生成与运行时消费

**生成**：确定性生成会给每条线索生成：

- `source_group`：physical / observation / document / testimony，按节点性质分配（入口 physical、终局 document、人物线/短局中段 testimony 等）；
- `source_note`：玩家可理解但内部使用（由上下文 `clue_details` 提供给 GM）的来源说明；
- `reveal_terms`：失败/大失败禁泄与未发现线索泄露检测关键词；
- `source_npc`：证词来源固定绑定生成的 `informant`；
- `requires_item`：入口之后文档线索绑定入口发放的公共关键道具「现场的物证」。

**运行时消费**：

- `tools/registry.py::_clue_source_ready`：`requires_item` 校验实际持有物（个人/公共可见），`source_npc` 校验本轮成功交涉或当面点名+成功检定；`source_note` 目前通过上下文 `clue_details` 注入 GM，不给玩家直出内部字段；`reveal_terms` 用于失败/大失败禁泄替换与未发现线索泄露检测。
- `ContextService._current_node.clue_details` 增加 `reveal_terms`；公开 `clue.discovered` 事件继续过滤 `node_id`/`conclusion_ids`/`source_npc`/`source_character`/`source_note`，避免内部来源泄露。
- 分层 LLM 指令要求输出上述字段；`normalize_generated_outline` 只补 `source_note`/`reveal_terms`，不会凭空造出 `source_npc`/`requires_item` 制造不可达门槛。

**回归**：`test_generated_clue_source_metadata_is_generated_and_consumed`（生成字段 + `_clue_source_ready` 拒绝/通过 + 上下文注入与元数据可见性）。

### P0-4 真实模型端到端：recovery 节点 + ending_generated 兜底

使用独立 SQLite `data/gen_eval_20261216_p0_revision5.db`、真实模型 `deepseek-flash`（`openai_compatible`）、两个全新房间；脚本 `scripts/p0_revision_acceptance.py`。

| 场景 | 验收夹具（仅为了强制进入边界路径） | 真实模型关键结果 | 产物 |
| --- | --- | --- | --- |
| recovery 节点触发 | 新房间（预设 `lighthouse_30`），把 `kn_01` 出口改成不可满足条件、预置提示耗尽；夹具同步蓝图哈希 | 1 个真实行动触发 `recovery.node.created`：节点 `recovery__kn_01__1`（“绕行：地下室铁门”），原因 `guide_attempts_exhausted`，`clock_min=6`、`recovery_scars=1`；GM 真实叙事承接“铁门纹丝不动，守塔人现身劝阻”；`story_eval pass`、`story_gates pass` | `data/golden/eval/p0_revision_recovery_20261216_*` |
| ending_generated 兜底完整收束 | 新生成式房间（海洋/调查/黑暗，真实模型开局），夹具清空 `endings` 并同步蓝图，将状态推进到终局节点 | 真实行动触发 `ending.reached`：`ending_id=ending_generated`、`kind=generated`、`title=未预设的收束`；房间 `status=ended`；GM 真实叙事完整收束并给出余韵结尾 | `data/golden/eval/p0_revision_ending_20261216_*` |

说明：

- recovery 房间蓝图漂移修复：`check_projection_drift` 现在忽略运行时 recovery 节点与临时 recovery 边（它们属于重规划状态而非生成期蓝图），其余字段变化照常报漂移。
- ending 房间的 `story_eval graph` / `blueprint.no_endings` 失败是**验收入口夹具主动清空 endings** 所致，用于证明“无任何预设结局可匹配时仍有兜底收束”，不是生成/运行时故障；兜底链路的 golden/eval/acceptance 报告已保留。
- 总体报告：`data/golden/eval/p0_revision_acceptance_20261216.json`。

## 二、P1：口径、指标与表述修订

### P1-1 adventure 截断口径统一

单一来源：`app/domain/story_inputs.py`。

| 阶段/通道 | 常量 | 上限 | 说明 |
| --- | --- | --- | --- |
| 房间持久化 `state.adventure_prompt` | `ADVENTURE_STORAGE_MAX_CHARS` | 1000 字 | 保留玩家完整设想，GM/后续重生成可用 |
| draft / 分层 LLM 提示 | `ADVENTURE_LLM_PROMPT_MAX_CHARS` | 500 字 | 控制 prompt 预算；`_draft_with_llm` 与 `StoryStageLLM._prompt_payload` 共用 |
| 生成故事 `premise` 摘要 | `ADVENTURE_PREMISE_MAX_CHARS` | 300 字 | 避免整段设想抄进故事梗概；确定性生成与 LLM fallback 共用 |

所有调用方使用 `clip_adventure`，不再散落魔法数字；回归 `test_adventure_truncation_constants_are_stage_specific`。

### P1-2 阶段 D 补充指标

- **必需事实召回率**：已有 `context_meta.required_fact_recall`（当前节点 `required_facts` 在 messages/retrieval/node 证据中的召回），写入回合快照 `required_fact_recall`，`story_eval` 聚合 `required_fact_recall_avg`；本轮确认保留并在验收报告中继续作为 gate。
- **线索来源可见性**（新增）：
  - 位置：`ContextService.build` → `context_meta.clue_source_visibility`；回合快照同名字段；`story_eval` 聚合 `clue_source_visibility_avg` / `clue_source_visibility_samples`。
  - 字段：`current_node_clues`、`with_source_metadata`、`source_visible_in_context`、`source_visible_rate`、`discovered_clues`、`discovered_with_source`、`discovered_source_rate`、`fields`。
  - 定义：当前节点/已发现线索中，至少带 `source_group/source_npc/source_character/requires_item/source_note` 之一的比例；用于观测来源信息是否足以支撑 GM 来源叙事。当前为诊断指标，不设为硬门槛。

### P1-3 对比表格式与平台特性表述

修正后的对比表（稳定列宽、不混用列数；服务器端文本呈现统一 markdown 表格）：

| 维度 | B 站真实跑团实录 | 当前平台 |
| --- | --- | --- |
| 主持人 | 真人 GM/KP 即兴演绎与临场裁定 | AI GM/故事 Agent 提议与叙事，规则引擎裁决 |
| 参与者 | 真人多人社交、场外讨论、打断与协作 | 真人玩家 + 可选 AI 同伴；AI 同伴行动需玩家采纳 |
| 时长与结构 | 2–5 小时单场，可跨多集战役 | 当前主打 30–60 分钟单局生成故事 |
| 世界背景 | 长期准备的世界观、旧案、人物秘密 | 自动生成结构化案件与 `gm_truth`，厚度仍在补 |
| 自由创造 | GM 可现场生成新场景/NPC/冲突/结局 | 开局前生成完整节点与结局；局中主要走既有节点 + 确定性 recovery |
| 规则裁定 | 真人裁量、可放水/改难度 | 骰点、状态、线索、物品、SAN、时钟、结局全部确定性裁决 |
| 表现层 | 语音、表情、动作、地图、道具、后期剪辑 | 以文本为主，可接语音/前端但非真人现场表演 |
| 可观测性 | 依赖 GM 记忆与人工复盘 | 事件流、回放、蓝图、四本账、量化指标可审计 |

**平台特性（非缺陷）**：**LLM/AI GM 只负责提议与叙事，不能自行裁决**。骰点结果、角色状态、线索发放、物品归属、时钟、结局条件与效果落库由确定性规则/工具层校验后执行；AI 同伴也只提交提议，由房主采纳后通过工具层执行。这保证可回放、可审计、不跳状态，也意味着平台不会用“LLM 直接改数值/硬编结局”的方式模仿真人 GM 的临场放水。

### P1-4 与手工完整背景故事的差距排序（P0 → P1 → P2）

**P0（影响“像完整故事”的核心缺口，优先做）**

1. **多 NPC 关系网与秘密层级**：当前确定性生成通常只有 1 个知情者，分层 LLM 可多 NPC 但缺稳定关系图、知识分层、信任/隐瞒行为绑定。
2. **独立证据组与误导线索**：线索仍多从同一 `case_facts`/`gm_truth` 派生，缺少刻意误导/半真证词/矛盾证词与多结论独立证据组设计。
3. **主题化结局与条件设计**：结局已具备标题/选项/终局旗标，但路线差异仍偏机制（clue 数/通用 flag），缺“不同价值选择 + 角色关系 + 真相认知”的主题化收束矩阵。

**P1（影响沉浸与耐玩度）**

4. **世界厚度**：历史、组织、地理、旧案、长期规则与多地点联动不足，世界书多为当前案件补充。
5. **角色暗线与同伴弧光**：玩家钩子已进入主线，但生成故事尚不稳定生成 `secret_line`/个人秘密/同伴目标变化。
6. **内容密度与节奏分层**：30 分钟 3–5 节点、线索 3–6 条；缺黑鸦堡级的高密度线索/触发/可选事件与三幕节奏的精细绑定。

**P2（产品形态/长期演进）**

7. **可选支线、多局复玩与跨会话战役**：多结局复玩、跨局记忆、角色成长与 NPC 关系延续仍未产品化。
8. **现场表演与社交层**：真人口吻表演、语音/画面/道具、玩家间社交与场外互动属于长期形态差距，不靠单轮生成修复。

## 三、P2：生成策略与路线图

### P2-1 NPC 关系网（2026-12-16 已落地基础版）

- 数据 schema：`npcs[].relations`（`target_npc_id`、关系类型、公开/秘密关系、影响下的行为）、`knowledge_tiers`（按 trust/结论解锁）、`secret` 与 `gm_truth` 的绑定片段、`voice`/`reluctance` 结构化。
- 生成策略：分层 LLM 的 `characters` 阶段输出关系边；`outline` 阶段要求至少一组“互相隐瞒/利益冲突”关系；确定性 fallback 生成 2 个关联 NPC（知情者 + 阻挠者/家属），禁止只生成孤立单人。
- 运行时：`npc_talk`、信任变化、`npc_events`、伪证与隐瞒行为消费关系字段；context 按信任可见性注入。
- 验收指标：`npc_count>=2`、`npc_relation_edge_count>=1`、`npc_knowledge_tier_count>=2`、关系影响行为事件数。
- **本轮落地**：`StoryGeneratorService._generated_npcs` 确定性生成知情者 + 沉默的见证人两名 NPC，含 `relations` 双向关系、`knowledge_tiers` 3 层、`secret`/`reluctance`/`truth_ref`；`ContextService` 运行时注入 `relations`/`truth_ref`；分层 `characters` 阶段指令要求关系网与知识分层；`narrative_depth_report` 统计 `npc_count/npc_relation_edges/npc_knowledge_tier_count`。

### P2-2 误导线索与独立证据组（2026-12-16 已落地基础版）

- 数据 schema：线索增加 `truth_status`（true / partial / misleading / forged）、`contradicts`、`clue_role`（direct / corroborating / red_herring）；结论 `evidence_groups`（每组独立来源要求）与 `refuting_clues`。
- 生成策略：每条主线结论至少 2 个独立证据组；至少 1 条半真/误导线索，其 `source_npc/source_note` 说明为何可能误导；`gm_truth` 明确“原文真相 vs 角色误认”。
- 运行时：形成结论时校验证据组独立性；误导线索不直接解锁真结局，必须被其他来源反证；叙事失败禁泄继续覆盖线索 `reveal_terms`。
- 验收指标：`independent_evidence_groups>=2`、`misleading_clue_count>=1`、`conclusion_refutation_coverage`、误导线索被叙事正确处理率。
- **本轮落地**：确定性线索带 `truth_status`/`clue_role`，新增 `clue_red_herring`（`source_npc=witness`，`contradicts=["concl_generated_source"]`，不进入真结论证据池，单独红鲱鱼结论）；所有结论带 `evidence_groups`；`_handle_form_conclusion` 强制跨独立证据组；`normalize_generated_outline` 自动补 `truth_status`/`clue_role`/`evidence_groups`；`narrative_depth_report` 统计误导线索与证据组。

### P2-3 主题化结局（2026-12-16 已落地基础版）

- 数据 schema：`endings[].theme_axis`（如真相/关系/代价/逃避）、`choice_requirements`（`truth_flags`、`relations`、`evidence_groups`、`sacrifice`）、`ending_matrix` 主题覆盖检查。
- 生成策略：至少覆盖“直面真相/保护关系/付出代价/离开/失败”等主题轴；每个结局的 `choice_narrative` 反映价值取舍，不再只是 `clues>=N`；条件由 `gm_truth` 结论旗标 + 关系/证据组合。
- 运行时：终局显式选择与检定结果语义分离（沿用 P2 既有 `choice_id/choice_source/check_result/ending_outcome`）；兜底 `ending_generated` 保留。
- 验收指标：`theme_axis_coverage`、每个结局的可达性报告、非默认结局占比、`ending_outcome` 语义完整性。
- **本轮落地**：确定性 7 个结局均带 `theme_axis`（truth/bond/alliance/self_preservation/containment/failure）、`value_tradeoff`、`choice_requirements`；`ending_ally` 条件加入 `trust:witness>=2` 以使用 NPC 关系；分层 outline 指令要求 ≥4 个主题轴与 `theme_axis/value_tradeoff`；`narrative_depth_report` 输出 `ending_theme_axes`。

### P2-4 可复玩性 / 跨局记忆 / 失败恢复路线

| 阶段 | 目标 | 关键能力 | 验收 |
| --- | --- | --- | --- |
| 近期 | 单局可复玩 | 同标签不同 seed 的世界书/NPC/线索变体，避免同一案件文本硬复用；内容池按标签扩展 | 同标签 5 局 `title/premise/clue_text` 去重率、`case_fact_specificity`≥0.9 |
| 中期 | 跨局连续性 | 角色/NPC/世界事件持久化档案；跨局记忆只注入已确认事实，不把上局计划当本局真相；角色成长/关系延续 | 两局连续验收：NPC 关系/角色物品延续一致、无跨局未确认事实泄露 |
| 中期 | 失败恢复 | 房间检查点自动/手动回滚、工具/状态/事件一致恢复；recovery 节点继续覆盖；超时/模型失败回滚不推进时钟 | 恢复后状态/背包/时钟/事件 seq 完全一致；失败回合时钟不变 |
| 长期 | 多集战役 | 战役级 SSOT/蓝图、幕间结算、长线伏笔生命周期与角色弧光 | 多集战役回放、伏笔回收率、跨集 NPC 关系变化审计 |

### P2-5 新节点/新结局测试矩阵

| 能力 | 单测 | 集成测试 | 真实模型端到端 | 验收指标/现状 |
| --- | --- | --- | --- | --- |
| 开局前生成新节点/新结局 | 生成器结构测试（现有） | `StoryService.instantiate` + blueprint roundtrip（现有） | S/M/L 新房间生成与对局（已有部分 C-2） | 节点数/路径长度/结局数/gates；已覆盖 |
| 运行时 recovery 新节点 | `test_replan_and_reachability.py`（物化/上限/代价/自动推进） | `test_resolve_node_materializes_recovery_node_and_auto_advances` | 2026-12-16 新房间 `p0_revision_recovery`：`deepseek-flash` 触发 `recovery__kn_01__1`，eval/gates pass | `recovery.node.created`≥1、cost/scars、叙事承接；已覆盖 |
| 运行时 ending_generated 兜底结局 | `test_generated_ending_fallback_closes_room_end_to_end`（现有 + 本轮补齐完整 act） | 工具层 resolve → ending.reached → room.ended | 2026-12-16 新房间 `p0_revision_ending`：`deepseek-flash` 完整收束 `ending_generated` | `ending_id=ending_generated`、`ending_kind=generated`、`status=ended`、叙事非空；已覆盖（夹具清空 endings） |
| 运行时 LLM 提议 dynamic 新剧情节点（受控） | `test_runtime_dynamic_story.py`：物化/上限/非法 payload/来源边/多拍延迟提交 | `resolve_node` 工具层生成 → `story.node.generated` → 返回原主线 | 2026-12-16 新房间 `dynamic_acceptance3`：`deepseek-flash` 触发 `dynamic__kn_01__1`，title=灯塔屋顶的湿脚印，返回 `kn_02a`；eval/gates pass | `dynamic_nodes_created`、节点 kind=dynamic、蓝图漂移忽略、事件审计；已覆盖 |
| 运行时 LLM 提议 dynamic 兜底新结局（受控） | `test_runtime_dynamic_story.py`：无预设 endings 时采用 `dynamic_ending` | `resolve_node` → `ending.reached` → `room.ended`、`ending_source=llm_proposed` | 2026-12-16 新房间 `dynamic_acceptance3`：`deepseek-flash` 提议 `dynamic_ending`（title=沉入潮线的钥匙），`ending_source=llm_proposed`；夹具清空 endings 使 graph/blueprint.no_endings 失败为预期 | `ending_id=ending_generated`、`ending_source`、完整收束；已覆盖 |

## 四、本轮回归

- 单测/集成：新增 `tests/test_p0_revision_batch.py`、`tests/test_p2_content_depth.py`、`tests/test_runtime_dynamic_story.py`；全量测试 **842 passed**；分层检查 `PASS`（11 层 / 127 app 模块 / 0 未归属）。
- 分层治理：新增 `app/domain/story_inputs.py`、`app/domain/story_truth.py` 已归入 L4 故事准备与内容包；`layers.py check` **PASS**（11 层 / 127 app 模块 / 0 未归属）；`layers.py render` 已更新 `docs/architecture/layers.json` 与 `PLATFORM_LAYERS.md`。
- **P2 真实模型验收（2026-12-16，新房间 `data/gen_eval_20261216_p2_content.db`，`deepseek-flash`）**：`story_eval pass`、`story_gates pass`、`required_fact_recall_avg=1.0`、`clue_source_visibility_avg=1.0`；`narrative_depth`：`npc_count=2`、`npc_relation_edges=2`、`npc_knowledge_tier_count=6`、`misleading_clue_count=1`、`conclusion_with_evidence_groups=2`、`max_evidence_groups=3`、`ending_theme_axis_count=6`；`gm_truth_validation.anchor_rate=1.0`；真实模型 2 行动中未自发提交 `dynamic_node`（如实记录；dynamic 节点/结局由单测/集成覆盖，未以夹具冒充真实模型触发）。产物：`data/golden/eval/p2_content_acceptance_20261216.json`、`p2_content_20261216_golden/eval/gates.json`。
- 真实模型验收（`deepseek-flash`，新房间，`data/gen_eval_20261216_p0_revision5.db`）：
  - recovery 房间：`story_eval pass`、`story_gates pass`、`required_fact_recall_avg=1.0`；`recovery.node.created` 已触发，节点 `recovery__kn_01__1`、`clock_min=6`、`recovery_scars=1`。
  - ending 房间：`ending_id=ending_generated`、`ending_kind=generated`、`room.status=ended`、`required_fact_recall_avg=1.0`、`clue_source_visibility_avg=1.0`、GM 真实叙事完整收束；`story_eval graph` 与 `blueprint.no_endings` 因验收夹具主动清空预设 endings 而失败，属于夹具预期结果。
- 动态节点/结局真实模型验收（`data/gen_eval_20261216_dynamic_acceptance3.db`，新房间）：
  - 节点房间：`deepseek-flash` 在真实行动中提交 `dynamic_node`（多拍节点先存 pending、结算时物化）→ `dynamic__kn_01__1`（“灯塔屋顶的湿脚印”）→ 返回 `kn_02a`；`story_eval pass`、`story_gates pass`。
  - 结局房间：夹具清空 endings 后，`deepseek-flash` 在 `resolve_node` 中提议 `dynamic_ending`（“沉入潮线的钥匙”），`ending_source=llm_proposed`、`ending_id=ending_generated`、room.status=ended；`story_eval graph` / `blueprint.no_endings` 因夹具清空 endings 预期失败。
  - 产物：`data/golden/eval/dynamic_story_acceptance_20261216.json`、`dynamic_node_20261216_*`、`dynamic_ending_20261216_*`。
- 真实模型验收产物：
  - `data/golden/eval/p0_revision_acceptance_20261216.json`
  - `data/golden/eval/p0_revision_recovery_20261216_golden.json` / `_eval.json` / `_gates.json`
  - `data/golden/eval/p0_revision_ending_20261216_golden.json` / `_eval.json` / `_gates.json`
