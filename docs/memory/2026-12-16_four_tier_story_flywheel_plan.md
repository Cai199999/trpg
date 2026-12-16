# 四档故事飞轮：30 / 45 / 60 分钟与未来更长（2026-12-16）

> 定位：把现有“统一回归飞轮（`flywheel_baseline.py` + `flywheel_service.py`）”升级为按故事时长分层的故事 Agent 优化飞轮；核心作用是通过 **评测 → 归因 → 改流程/提示/校验 → 分层回归 → 晋升/回滚** 逐渐训练故事 Agent，使其在**故事输出质量**与**人机协同交互质量**两方面持续提升。  
> 边界：当前不包含跨局记忆、跨局战役、可复玩/多局继承；未来更长档先定义为**单局更长时间/更多幕与序列**，如以后需要跨局连续再单独开篇。  
> 原则：验收使用新房间；交付验证用真实模型 `deepseek-flash`，不静默回退 mock；确定性硬约束优先于软评分；不 `git push`。

## 一、四档飞轮定义

| 档位 | 场景代号 | 目标时长 | 定义节点 / 单局路径 | 幕 / 序列 | 人物与同伴 | 主要验证目标 | 建议样本 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| S | `story_30` | 30 分钟 | 3–5 / ≥3 | 1–3 幕 / 2–4 序列 | 1–2 玩家，可无 AI 同伴 | 快速结构闭环、短局叙事、基础交互、低成本高频回归 | 真实模型 3 个新房间 |
| M | `story_45` | 45 分钟 | 10–12 / ≥8 | 3 幕 / 4–8 序列 | 1–4 玩家 + 可选 AI 同伴 | 中程一致性、线索与伏笔、人物关系、协同节奏 | 真实模型 2–3 个新房间 |
| L | `story_60` | 60 分钟 | 12–15 / ≥10 | 3 幕 / 6–10 序列 | 1–4 玩家 + AI 同伴 | 长上下文记忆/RAG、多线伏笔、recovery/overdue、多人协同 | 真实模型 2 个新房间 |
| XL | `story_long`（未来） | >60 分钟，可先定义 90–120 分钟 | 待定（按幕/序列扩展） | 4+ 幕 / 多序列 | 多人 + AI 同伴 | 超长单局一致性、跨幕弧光、长期人机协作与节奏 | 先 1–2 个新房间，成本高时低频跑 |

每档独立维护：

- 场景输入矩阵：题材/风格/机制、冒险设想、角色钩子、玩家人数、AI 同伴、难度。
- 基线文件：`data/golden/flywheel/v4_story_30.json`、`v4_story_45.json`、`v4_story_60.json`、`v4_story_long.json`。
- 分档阈值与权重配置（不同档位不能共用同一套“行动数/节奏/伏笔”阈值）。
- 每档独立回归判定，避免用 30 分钟门槛误杀 60 分钟长局。

## 二、每个飞轮测什么

### 1. 故事生成输出质量（开局前）

- 结构：`story_eval`、`story_gates`、蓝图投影/漂移、`validate_blueprint`。
- 深度结构：`story_depth`（主题、世界事实、角色档案完整率、弧光、事件图覆盖/孤儿、欲望冲突、场景计划、伏笔 records）。
- 规划：`story_planning`（指南针/滚动视野波数、Fabula/Syuzhet 条目、knowledge gate、一致性 error/warning）。
- 审查：`story_review`（error/warning、9 维 rubric、分段退化、revision_count、核心快照保护）。
- 内容：`narrative_depth`、`case_fact_specificity`、`clue_source_visibility`、误导线索、证据组、主题轴覆盖。
- 成本：分层生成耗时（默认关闭，开启时看阶段耗时/token）、开局准备时长。

### 2. 对局中学生 Agent 输出质量

- 节点推进：路径节点数、完成率/结局率、锚点命中率、recovery/dynamic 节点触发与返回。
- 事实与线索：`required_fact_recall_avg`、`clue_source_visibility_avg`、核心线索获取率、结论形成率、证据独立性、推理命中率。
- 契约与一致性：单公开检定/回合、单 AI 消息/叙事、无可见工具错误、无 secret/secret_line/node/ending/dm 泄露、无未发现线索提前揭示。
- 节奏与恢复：引导耗尽、重规划、终局等待信息/代价率、重复行动率、未解决伏笔超期、拒绝/异常回滚。
- 叙事质量：rubric 软评审、场景/地点漂移 warning、AI 痕迹短语、文风一致、NPC 口吻与关系一致。

### 3. 人机协同交互质量（重点新增）

区分“AI 自己写得怎么样”与“人类玩家与 Agent 协同得好不好”：

| 维度 | 指标/事件 | 期望方向 |
| --- | --- | --- |
| 玩家主动权 | AI 替玩家做决定次数、`ask_player` 恰当使用、终局等待是否让玩家显式选择 | 替玩家决定 = 0；该问才问 |
| 轮转与边界 | AI 同伴只提议、玩家采纳/拒绝比例、AI 发言计数、系统确认不冒充 AI | 不抢话、不越权 |
| 事实落地 | 响应引用当前场景/已知线索/已确认事实的比例、无未来信息泄漏 | 越高越好；泄漏 = 0 |
| 适应与恢复 | 玩家偏离主线后的重规划、recovery/dynamic 节点、失败前进代价、checkpoint 回滚 | 合理恢复成功、不卡死 |
| NPC 互动 | 关系/信任变化、NPC 拒绝/隐瞒符合 knowledge_tiers、口吻一致 | 行为与关系状态一致 |
| 协作修订 | 真人 GM 修改 brief/story、玩家采纳/拒绝 AI 提案、反馈/纠偏、最终文本被采纳率 | 记录接受/拒绝；不要无声覆盖 |
| 可读性与时延 | 行动响应时延、回答完整度、重复叙事率、等待回合空转率 | 时延/重复/空转下降 |
| 主观协同 | 协同 rubric：是否跳戏、是否打断沉浸、是否给玩家留空间、NPC 对话潜台词 | 软指标，不作为唯一硬门槛 |

建议定义：

```text
collaboration_score =
  0.20 * agency_score          # 玩家决定权 / ask_player / 终局等待
+ 0.20 * grounding_score       # 事实/线索/场景依据，无提前泄露
+ 0.20 * role_consistency_score# GM/NPC 口吻、关系、边界一致
+ 0.15 * adaptation_score       # 偏离/失败/恢复/动态节点
+ 0.15 * turn_taking_score      # 轮转、AI 提议、不抢话、不代答
+ 0.10 * responsiveness_score   # 时延、重复、空转、可读性
- correction_penalty           # 人类纠偏/拒绝 AI 提议/系统回滚等负向修正
```

### 4. 成本与效率

- LLM 调用数、prompt/completion/total tokens、单次/行动平均延迟。
- 分层生成耗时、开局时长。
- 可按档位设置预算：S 档高频低成本，L/XL 档允许更高预算但必须记录。

## 三、飞轮的奖励与惩罚机制（分层训练信号）

当前已有 `compare_to_baseline` 是“回归门禁”；升级为四档飞轮后，形成**硬惩罚 + 软惩罚 + 正向奖励 + 晋升门槛**四层信号。

### 1. 硬惩罚（一票否决 / 阻断晋升）

任何一项触发：`hard_pass = false`，禁止晋升基线，CLI 返回非 0：

- 泄露：secret / secret_line / node / ending / dm 泄露 >0；
- 状态/契约错误：`errors>0`、`checks_missing_state>0`、`unlinked_effects>0`、工具失败超过档位阈值（默认 0）；
- 知识边界：gm_truth/未来线索/越权知识泄漏 >0；
- 结构/门禁：`story_gates` fail、`story_eval` fail、蓝图投影漂移、`consistency_check.ok=false`；
- 验收规范：使用 mock 冒充真实模型验收、复用历史房间（流程违规）；
- 终局完整性：到达结局但无结束状态/结局语义缺失/无法收束。

### 2. 软惩罚（扣分 / 记 issue / 触发修订）

不直接阻断，但进入 shaped negative：

- 完成率、结局率、锚点命中率、`required_fact_recall_avg`、`clue_source_visibility_avg` 相对同档基线下降超过阈值；
- 矛盾/拦截、引导耗尽、重复行动、终局等待空转、工具失败增加；
- 伏笔超期比例、`foreshadowing_plan` 操作缺失、未回收率高于档位阈值；
- 场景计划退化、后段质量下降、rubric warning、NPC 同质化、AI 痕迹短语；
- 经验不足/异常恢复代价过高、玩家纠偏次数、AI 提议拒绝率异常偏高或异常低；
- 成本/时延超过档位预算。

### 3. 正向奖励（shaped positive）

只用于同档对比与改进排序，不替代硬门槛：

- 生成质量：主题/角色/事件图/场景计划/伏笔覆盖率高，`story_review` 0 error/0 warning、 rubric 全 pass；
- 对局质量：完成/结局、高事实召回、核心线索与结论形成、推理命中、合理证据独立性；
- 协同质量：玩家主动权保留、AI 同伴提议被合理采纳、NPC 关系/口吻一致、玩家偏离可合理恢复、无代答抢话、低重复/低空转/低延迟；
- 效率：更少 token、更低平均响应延迟、更低异常回合。

### 4. 按档位的阈值原则

- 30 分钟档：动作数和预算最低，重点看快速完成、基础输出与短交互；允许更少节点/伏笔；
- 45 分钟档：增加中程线索/伏笔/协同阈值；
- 60 分钟档：增加长上下文/RAG/记忆、多线、恢复、长程协同阈值；
- 未来长档：按幕/序列进度与长期保持，不直接套用 S/M 阈值。

同一个改动只有在**对应档位**满足：

```text
hard_pass == true
AND no_regression_vs_tier_baseline
AND tier_score >= baseline_tier_score - epsilon
```

才可更新该档基线（晋升）；否则记录原因并拒绝/回滚。

### 5. 防止奖励欺骗

- 硬约束永远先于软分数；
- 真实模型 + 新房间验收，禁止 mock 刷分；
- 真实模型非确定性：单次随机波动用多局均值/置信区间，不据单局涨跌晋升；
- 人类/LLM 软评审只是辅助信号，不单独决定晋升；
- 记录每次基线更新的模型、场景、代码版本、指标、失败项与数据路径。

## 四、如何“逐渐训练”故事 Agent

初期不是直接微调底模，而是**策略/流程训练**：

```text
该档新房间跑批
→ 汇总生成/对局/协同/成本指标
→ 硬惩罚与软惩罚归因（失败分类）
→ 改提示词/工具/校验/规划/上下文/策略
→ 同档回归 + 跨档防退化
→ 晋升该档基线（或回滚）
→ 下一批新房间验证
```

后续可升级的“训练”形态：

1. **人工/LLM 校准的奖励模型**：用真实评审数据训练/校准软评分器，仅做排序与 shaped reward；
2. **失败轨迹数据资产**：按档位保存 room、事件流、快照、故事蓝图、审查 issue、AI 提议/采纳/拒绝、人类纠偏记录；
3. **自动实验管理**：每组改动跑同档多局，自动比较 baseline，输出 promote/reject/rollback 建议；
4. **可选模型微调**：当数据与评测稳定后，再考虑用高质量轨迹微调 planner/narrator 小模型，但仍保留确定性硬门槛与回归飞轮。

## 五、实现路线

### F0：四档飞轮骨架（先统一口径）

- 新增档位配置（如 `app/domain/story_flywheel_config.py` 或配置表）：
  - duration_min、定义节点/路径最小、acts/sequences、样本数、权重、硬/软阈值；
- 把 v4 指标接入 `flywheel_service.summarize_room/aggregate`：
  - `story_depth`、`story_planning`、`story_review`、`foreshadowing_lifecycle`、`narrative_depth`；
- `scripts/story_flywheel.py`（或扩展 `flywheel_baseline.py`）支持 `--tier story_30|45|60|long`；
- 每档独立 baseline JSON 与回归报告；测试固定阈值和分档逻辑。

### F1：人机协同指标与真实基线

- 在事件/快照中收集：
  - ask_player 使用、终端等待信息/代价、AI 提议请求/采纳/拒绝、GM brief/修改、人类纠偏/文本采纳、玩家提示/引导反馈；
- 新增 `collaboration_report`：
  - agency、grounding、role_consistency、adaptation、turn_taking、responsiveness、correction；
- 用真实模型 `deepseek-flash` 为 30/45/60 各档新建基线（新房间，禁止复用）；未来长档预留。

### F2：失败归因、实验与晋升闭环

- 失败分类器：结构/生成深度/线索因果/知识边界/节奏/协同/工具/成本；
- 每档报告输出 top issues 与改进建议；
- 实验记录：改动描述、代码版本、模型、档位样本、基线对比、晋升/拒绝；
- 自动 promote/reject 建议，但保留人工确认（避免自动误升）。

### F3：未来长档与可选训练

- 定义 `story_long` 档位的单局长时规格与验收协议；
- 低成本先用少量新房间验证；
- 视数据成熟度再引入奖励模型/微调，不先押注训练基础设施。

## 六、当前与目标的差距（先讲清楚）

当前已有：

- `flywheel_service.py` + `scripts/flywheel_baseline.py`：房间指标、角色 Agent、成本收益、`compare_to_baseline` 阈值回归；
- `story_eval` / `story_gates` / `story_review` / `story_depth` / `story_planning` / `foreshadowing_lifecycle`：v4 生成与对局审查指标；
- 真实模型新房间验收脚本与产物。

当前缺：

1. 尚未把上述 v4 指标接入统一飞轮汇总与阈值；
2. 尚未按 30/45/60/未来长档建立独立基线与门槛；
3. 尚未采集/汇总人机协同专项指标（AI 提议采纳、人类纠偏、ask_player 质量、代答率等）；
4. 尚未形成自动归因/实验管理/晋升回滚闭环；
5. 当前是评测门禁飞轮，不是自动强化学习训练循环。

## 七、Agent 飞轮层次：AI 辅助 KP 与 AI 玩家分别独立

四档故事飞轮（30 / 45 / 60 / 未来长档）回答“不同长度故事是否越来越好”；在它们之上统一维护 **Agent 飞轮层次**，其中至少拆成两个**互相独立**的子飞轮，不能把 KP 与 AI 玩家混成一个平均分：

### 7.1 AI 辅助 KP Agent 飞轮（`kp_agent`）

范围：AI 主持/KP/GM 主叙事、工具规划与裁定提议、GM 辅助（`gm-assist`）、故事筹备与故事生成（story-prep）等对主持人侧的输出。

独立指标：

- 输出质量：`story_eval` / `story_gates` / `story_review`、rubric、场景/节奏/文风、NPC 口吻与暗线边界；
- 交互契约：单公开检定/回合、单 AI 消息/叙事、无工具错误、无 secret/secret_line/node/ending/dm 泄露、无未发现线索提前揭示；
- 协同质量：GM 辅助建议被人类 GM 采纳率、story-prep 修改被采纳/确认率、玩家对 KP 输出的赞/踩反馈；
- 成本：规划/叙事阶段 token、首响与平均时延、重试率。

独立奖励/惩罚：

- 正向：rubric pass、事实召回高、玩家有帮助反馈（up）、GM 辅助被采纳、无违约回合；
- 硬惩罚：泄露、状态/契约错误、知识边界越权、故事蓝图/结构失配、玩家踩后仍重复同类错误等；
- 基线文件：`data/golden/flywheel/agent_kp.json`。

### 7.2 AI 玩家 Agent 飞轮（`ai_player_agent`）

范围：AI 同伴/AI 玩家在讨论区的提议、角色化发言、行动建议与协助演绎。

独立指标：

- 提议质量：提议合法性、和当前场景/角色知识的一致性、被玩家采纳/拒绝率、重复提议率；
- 角色化：角色口吻一致性、是否替玩家做决定、是否抢话/越权/代答、是否泄露不该知道的信息；
- 协同：轮转等待、AI 提议是否只提议不裁决、拒绝后是否退化、响应时延；
- 玩家反馈：AI 玩家输出消息的赞/踩比例与理由。

独立奖励/惩罚：

- 正向：被采纳且推进剧情/讨论的提议、角色口吻稳定、玩家有帮助反馈（up）、合理沉默/不抢话；
- 硬惩罚：替玩家做决定、越权裁决、知识越权、泄露秘密、刷屏/重复；
- 基线文件：`data/golden/flywheel/agent_ai_player.json`。

### 7.3 层级关系与反馈采集

- 故事飞轮 `story_30 / story_45 / story_60 / story_long` 是横轴（按时长分层）；
- Agent 飞轮 `kp_agent / ai_player_agent` 是纵轴（按 Agent 角色独立），两者报告可按交叉维度查看：
  - 30 分钟里的 KP 表现 vs 60 分钟里的 KP 表现；
  - AI 玩家在短局/长局/多人房间中的提议接受率与角色一致性。
- 后续若保留角色创建 Agent，作为同层辅助子类 `character_agent`，同样独立统计，不混入 KP/AI 玩家主分。
- 单条 Agent 输出反馈入口已落地：
  - 前端每个 Agent 输出气泡右下角显示赞/踩按钮；
  - 提交到 `POST /api/v1/feedback/agent-message`；
  - 写入 `Feedback`：`target_type=message`、`dimension=helpful`、`score=5/1`、`target_id=agent:<agent_type>:<message_id>`；
  - `agent_type` 区分 `kp_agent / ai_player_agent / character_agent`，不写入公开事件流；
  - 对应故事飞轮报告可按 `agent_type` 拆分“有帮助率”与踩的集中问题。

### 7.4 晋升规则

Agent 飞轮同样执行：

```text
hard_pass == true
AND no_regression_vs_agent_baseline
AND agent_score >= baseline - epsilon
```

KP Agent 与 AI 玩家 Agent 各自独立晋升、独立回滚；任一子飞轮回退不阻断另一子飞轮晋升，但必须在同一个故事档位回归报告中汇总展示。

## 八、F0/F1 进展（2026-12-16）

### 已落地

- 新增 `app/domain/story_flywheel.py`：
  - 四档配置 `story_30 / story_45 / story_60 / story_long`（时长区间、样本数、各档回归阈值）；
  - `tier_for_duration` / `get_tier_config`；
  - Agent 飞轮配置：`kp_agent` / `ai_player_agent` / `character_agent` 独立基线与权重规划；
  - `summarize_agent_feedback`：按 `target_id=agent:<agent_type>:<message_id>` 汇总赞/踩与 helpful_rate；
  - `summarize_collaboration`：提问/回答率、终局等待、AI 提议 accepted/rejected/acceptance_rate、GM 辅助采纳率、Agent 反馈、协同分（有数据才计入）。
- `flywheel_service` 扩展：
  - `summarize_room` 新增 v4 指标：`clue_source_visibility_avg`、`story_depth_profile_complete_rate`、`story_event_graph_orphans`、`story_desire_conflict_coverage`、`story_scene_plan_coverage`、`story_planning_consistency_ok`、`story_review_ok/error/warning/revision`、`foreshadowing_paid/overdue/unresolved_rate`、`narrative_misleading_clues`、`narrative_npc_relation_edges`、`narrative_ending_theme_axis_count`；
  - 新增 `collaboration` 与 `helpful_rate`；`duration_min` 自动映射 `story_tier`；
  - `aggregate` 聚合 v4/协同/Agent 反馈；
  - `compare_to_baseline` 支持 `tier=` 档位阈值，并增加 v4 硬/软规则：规划一致性、事件图 orphan、review error、线索可见性下降、角色档案完整率下降、伏笔超期增加、review warning 增加等；
  - `report_markdown` 展示档位、深度/规划/审查/伏笔/协同/反馈指标。
- `scripts/flywheel_baseline.py`：
  - 读取房间 `Feedback` 行、`time_target_min` 传入 summarize_room；新增 `--tier` 支持按档位比较基线；
  - 无房间 mock/真实场景仍保持原行为。
- 新增 `scripts/story_flywheel.py`：单房间四档飞轮报告/基线比较 CLI，读取 TurnSnapshot/Feedback/事件与 run_sheet，输出 tier、summary、collaboration、comparison。
- 新增 `tests/test_story_flywheel_v4.py`（5 个测试）覆盖档位映射、v4 与协同指标、聚合、分档阈值、Agent 反馈拆分。

### 单房间验证

- 对真实模型 smoke 房间 `data/gen_eval_20261216_generation_smoke.db`（《无声的档案》，30 分钟）运行 `scripts/story_flywheel.py`：
  - `tier=story_30`；
  - `required_fact_recall_avg=1.0`、`clue_source_visibility_avg=1.0`；
  - `story_depth_profile_complete_rate=1.0`、`event_graph_orphans=0`、`story_planning_consistency_ok=true`、`story_review_ok=true`；
  - `foreshadowing_paid=3`、`foreshadowing_overdue=1`、`unresolved_rate=0.25`；
  - 同档基线自比较 `regression=false`。
- 基线文件：`data/golden/flywheel/story_30_smoke_20261216.json`（单房间冒烟基线，正式档位基线需按 3 个新房间真实模型样本单独固化）。

### 下一步（F2/F3）

- 用真实模型各跑 30/45/60 档的新房间样本，固化正式 `v4_story_30/45/60` 基线；
- 分别固化 `agent_kp.json` / `agent_ai_player.json` 真实模型 Agent 飞轮基线；
- 增加失败归因、实验记录、promote/reject/rollback 元数据；
- 补充 AI 玩家提议/人类纠偏的更多协作事件采样。

## 九、F2 进展（2026-12-16）

### 已落地

- Agent 飞轮独立记分卡：
  - `summarize_agent_flywheels` 从协同/反馈/质量指标拆出：
    - `kp_agent`：事实召回、线索可见性、GM 辅助采纳、KP 反馈、review/泄露硬约束；
    - `ai_player_agent`：AI 提议接受率/处理率、反馈、发言数；
    - `character_agent`：角色 Agent 反馈。
  - `summarize_room` 输出 `agent_flywheels`；`aggregate` 汇总各 Agent `score_avg` 与反馈。
- 晋升判定：
  - `hard_flywheel_passed`：泄露、状态/契约错误、规划一致性、事件图 orphan、review error 等硬门槛；
  - `flywheel_quality_score`：完成率/召回/锚点/线索可见性/深度完整率/协同分的可用加权（有数据才计入）；
  - `promotion_decision`：输出 `promote / reject`、`hard_pass`、回归状态、分数与原因。
- 失败归因：
  - `failure_attribution` 按 knowledge / structure / foreshadowing / collaboration / content 分类输出问题清单。
- CLI：
  - `scripts/story_flywheel.py` 输出增加 `promotion`、`failure_attribution`，非 promote/回归时退出码 1；
  - `scripts/flywheel_baseline.py` 提供 baseline 时同样写入 `promotion`、`failure_attribution`。
- 测试：`tests/test_story_flywheel_v4.py` 扩展 Agent 记分卡、晋升判定、失败归因与报告字段测试。

### 验证

- 对 smoke 房间重新生成 `data/golden/flywheel/story_30_smoke_20261216.json`：
  - `promotion=promote`（hard_pass=true、无回归、score 1.0）；
  - `failure_attribution` 正确识别 `foreshadowing.overdue`；
  - `agent_flywheels` 分别输出 KP / AI 玩家 / 角色 Agent 记分卡。
- 全量测试：见本轮回归；分层检查 PASS。

### 仍需

- 正式 30/45/60 档各 2–3 个真实模型新房间样本与 `v4_story_*` 基线；
- `agent_kp.json` / `agent_ai_player.json` 真实模型独立基线；
- 更多 AI 提议/人类纠偏/玩家赞踩真实样本积累。
