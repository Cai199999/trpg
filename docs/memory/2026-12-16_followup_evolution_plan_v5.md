# 故事 Agent 后续演进计划 v5（2026-12-16）

> 上位计划：`2026-12-16_story_depth_evolution_plan_v4.md`（D0–D5 已落地）、`2026-12-16_four_tier_story_flywheel_plan.md`（F0–F2 已落地）。  
> 范围：在 v4 结构化故事深度、四档故事飞轮、Agent 飞轮层次、单条 Agent 反馈入口、真实模型验收基础上，继续把“评测—归因—优化—晋升”闭环跑实，提升故事输出质量与人机协同交互质量。  
> 明确不做：跨局记忆、跨会话战役、可复玩/多局继承。  
> 验收纪律：新房间；真实模型 `deepseek-flash` 交付验收；mock 仅用于链路/确定性回归；不静默回退 mock；未经用户确认不推送。

## 一、当前已完成基线

### 故事生成与深度结构
- `StoryBlueprint` 六阶段 SSOT、`story_depth`（主题/世界事实/角色档案与弧光/事件图/欲望冲突/幕序列/场景简报/伏笔记录）、`story_planning`（指南针+视野滚动规划、Fabula/Syuzhet、一致性检查）、`story_review`（确定性审查、9 维 rubric、分段质量、有界修订、核心快照保护）。
- 真实模型验收：
  - D1 30 分钟新房间：结构深度/规划/审查通过，`story_eval pass`、`story_gates pass`；
  - D2/D3 30 分钟新房间、D4 30 分钟新房间、45 分钟长局新房间、分层 LLM 六阶段新房间均完成真实模型验收并留存产物；
  - 动态节点/兜底结局真实模型验收通过（`dynamic_node` / `dynamic_ending`）。

### 飞轮与反馈
- `story_flywheel.py`：30/45/60/未来长档配置与独立阈值；Agent 飞轮层 `kp_agent` / `ai_player_agent` / `character_agent` 独立记分卡；
- `flywheel_service.py`：v4 指标、协同指标、Agent 反馈、`compare_to_baseline(tier=...)`、`promotion_decision`、`failure_attribution`；
- `scripts/story_flywheel.py` 单房间分档报告；`scripts/flywheel_baseline.py` 支持 `--tier` 与反馈读取；
- 前端每个 Agent 输出气泡右下角 👍/👎 反馈；`POST /api/v1/feedback/agent-message` 按 `agent_type` 归因写入 `Feedback`。

### 当前已知质量缺口（真实 LLM 深度评审 8 条）
1. `duplicate_npc_function`：两名 NPC 作用、回避句式雷同；
2. `antagonist_absent`：关键反派缺少 NPC 条目/外貌/欲望；
3. `protagonist_stake_missing`：主角自身没有欲望/恐惧/代价；
4. `prop_provenance_gap`：终局关键道具缺少前两幕埋设/来源；
5. `notebook_owner_unclear`：采访笔记本归属/获取路径不清；
6. `payoff_without_setup`：敲击声 reveal 缺少前置 setup；
7. `tide_phase_ambiguity`：退潮/涨潮时间锚与旧夜时间混用；
8. `info_overload_per_scene`：单幕必须事实与伏笔操作过密。

### 当前回归
- 全量测试 **871 passed**；
- 分层检查 **PASS**（11 层 / 133 app 模块 / 0 未归属）。

## 一·补充：既有设计与复用约束（不重复造）

以下能力已经存在，后续演进只做“接入、统一、审计、扩展”，不重新设计：

1. **调度 Agent 已存在**：`app/application/ai_director_agent.py` 的 `AIDirectorAgent`
   - 已负责开机 AI 同伴自我介绍顺序、故事输出后/讨论区的发言调度；
   - 只读取公开桌面信息与角色公开档案，不把暗线/秘密传给其他角色；
   - 后续演进是在现有 `AIDirectorAgent` 上扩展子 Agent 编排（如 Planner/Narrator/Reviewer/NPC/上下文管理），**不是新建一个调度 Agent**，且继续保持“公开信息调度”与角色知识隔离。

2. **玩家角色注入开关已存在**：`story_injection`
   - 已有 `none / kp / story_agent` 三种模式与默认策略（retained 默认不注入；准备阶段显式选择；人类 KP 模式默认 `kp`；AI 主持模式默认 `story_agent`）；
   - 运行期 `ContextService.character_for_story_context` 已按开关过滤背景/暗线/钩子字段；GM 辅助也已按 `kp` 模式筛选角色资料；
   - 后续演进是**复用同一开关做全链路一致性检查/审计**：
     - 生成 draft/finalize 阶段使用玩家角色卡时同样遵守注入模式；
     - 新增子 Agent、上下文筛选/摘要、AI 调度、飞轮采样不得绕过开关；
     - 增加“注入模式 → 可见字段”的审计事件与测试覆盖；
     - 不重新造一个注入开关，也不把 `story_injection` 的用户选择覆盖成默认全量注入。

## 二、P0：补正式真实模型飞轮基线（F2 收尾）

目标：当前只有单房间冒烟基线 `story_30_smoke_20261216.json`；需要正式分档与 Agent 基线。

### P0-1 四档正式基线
- 新增/完善基线批量脚本（建议 `scripts/story_tier_baseline.py`）：
  - 每个房间新库/新房间；禁止复用历史房间；
  - 真实模型 `deepseek-flash`；若额度/网络失败如实记录，不 mock 伪造；
  - 自动对局动作按当前节点标题生成并选择**可用**终局路线（`available_ending_choices`）；
  - 每局结束后输出 `flywheel_service.summarize_room` 指标并聚合为档位 summary；
  - 支持 `--tier story_30|story_45|story_60|story_long --rooms N --out ...`。
- 采样：
  - `story_30`：3 个新房间；
  - `story_45`：2–3 个新房间；
  - `story_60`：2 个新房间；
  - `story_long`：先定义结构，成本允许后补 1–2 个。
- 固化文件：
  - `data/golden/flywheel/v4_story_30.json`
  - `data/golden/flywheel/v4_story_45.json`
  - `data/golden/flywheel/v4_story_60.json`
  - `data/golden/flywheel/v4_story_long.json`（可选）
- 验收：每档 `hard_flywheel_passed=true`；`promotion` 规则可执行；报告中包含 v4 深度/规划/审查/伏笔/协同/Agent 记分卡。

### P0-2 Agent 独立飞轮基线
- `agent_kp.json`：
  - 指标：故事结构/审查、事实召回、线索可见性、GM 辅助采纳率、KP 反馈 `helpful_rate`、泄露/工具失败；
  - 建议样本：至少 3 个真实房间（可复用档位基线的房间数据重新按 Agent 切分，注意保持归因清晰）。
- `agent_ai_player.json`：
  - 指标：AI 提议总数/接受率/拒绝率/未处理率、AI 玩家发言、角色一致性人工/LLM 诊断、AI 玩家反馈 `helpful_rate`；
  - 需要至少一组包含 AI 同伴/AI 玩家提议的真实新房间验收。
- 验收：两个子飞轮独立输出分数、独立比较基线；不合并为一个总分。

## 三、P1：反馈与协同采集深化

### P1-1 反馈入口增强
- 当前 👍/👎 只写 `score=5/1`，comment 为空；增加：
  - 点击后可选原因标签：`跳戏`、`重复`、`解释腔`、`事实错误`、`节奏太快/太慢`、`NPC 不一致`、`AI 越权`、`有帮助`；
  - 可选一句话备注；
  - 前端仍保持右下角紧凑样式，不破坏气泡点击记笔记；
  - 后端沿用 `Feedback` / `target_id=agent:<type>:<message_id>`，可把原因写入 `comment` 结构化前缀或新增字段（优先不改表结构）。
- 验收：KP/AI 玩家/角色 Agent 反馈均可按原因聚合。

### P1-2 协同事件采样补齐
- 采集：
  - 真人 GM 修改 `story_brief` / 批准故事草稿的次数与后续采用；
  - 玩家拒绝/采纳 AI 提议后的下一回合结果；
  - 玩家纠偏/编辑次数、失败/重试/恢复回合；
  - `ask_player` 回答率、终局等待信息/代价响应；
  - 多人房间轮转与 AI 同伴不抢话/不代答违规计数。
- 接入 `summarize_collaboration` 与 `report_markdown`；
- 给 `kp_agent` / `ai_player_agent` 各自补充独立 penalty/reward 规则。

## 四、P1：消化真实 LLM 评审的 8 条问题

把 8 条 review warning 转为生成器/校验器可执行改进：

1. **NPC 差异化**：为两张 NPC 卡片强制不同：
   - 不同欲望/恐惧/弱点/口癖/句式；
   - 同一场景不能都只用“岔开话题/别急着下结论”回避；
   - 生成后 `story_review` 检查 NPC 对话/秘密/目标重复度。
2. **反派实体化**：事件中的幕后人物必须落入 `npcs` 或明确的 `antagonist` 字段，带目标/手段/声音/压力。
3. **主角 stakes**：`protagonist_profile` 强制包含个人代价、恐惧与关系绑定，并进入场景简报。
4. **关键道具来源**：终局/节点 `key_items` 生成 `key_item_provenance` 或纳入伏笔 records，确保前文有 setup。
5. **物品归属/获取路径**：角色物品与节点道具来源不混用；`required_facts` 明确“谁持有/如何获得”。
6. **reveal 前必须有 setup**：`foreshadowing_plan` 中 `reveal` 前必须有同 id 的 `plant/advance`，否则审查 error。
7. **时间锚一致性**：多夜/多时间段故事必须生成 `timeline_anchors` 区分；数字时间/日期进入确定性时间校验。
8. **单幕信息密度**：限制单节点 `required_facts` + `foreshadow_ops` 总量（按档位/幕配置），超出 warning/拆分场景。

验收：
- 真实模型新房间生成 + 真实 LLM 评审（`max_tokens>=8192`）复测，8 类问题至少显著减少；
- 对应确定性单测（构造错误样本被审查拦截/修复）与真实新房间验收记录。

## 五、P1/P2：LLM 深度评审可选闭环

- 默认仍 `STORY_REVIEW_LLM_ENABLED=false`；真实模型验证通过后可作为可选软评审。
- 配置/调用注意：`deepseek-flash` reasoning 需要 `max_tokens>=8192`；空正文/解析失败只记 warning，不阻断确定性硬门槛。
- 在 `story_review` 中记录 `llm_issues`、`revision_count`、`revision_diff`；
- 可选：将 LLM 评审的 warning 回灌为下一次生成的提示/模板修订，但只做软优化，不覆盖硬事实。

## 六、P2：分层 LLM 生成延迟与默认策略

当前分层生成：
- 六阶段真实模型验收通过（约 107.7s 与 166.7s），字段完整性/规划/审查/eval/gates 通过；
- 仍默认关闭，主要瓶颈为 outline/world/characters/scene_cards 阶段耗时。
后续：
1. 阶段缓存/增量缓存：相同上游与请求签名复用阶段产物；
2. 异步预生成：房间创建/等待阶段后台生成，开始游戏时只等未完成阶段；
3. 默认策略：仅对长故事/用户选择开启分层 LLM；30 分钟短局继续确定性 fallback；
4. 验证模型产物主导 v4 字段（而非全部依赖 fallback）：对比模型字段输出率，必要时强化阶段 prompt/schema。
验收：
- 新房间分层生成耗时显著下降；
- 真实模型下 story_depth/story_planning/story_review 仍完整通过，无额外 drift/gates 失败。

## 七、P2/F3：未来长档、实验管理与可选训练

1. **`story_long` 档位**
   - 定义 90–120 分钟单局的幕/序列预算与采样成本；
   - 先 1–2 个新房间真实模型验收，观察超长上下文、RAG、伏笔超期与协同；
   - 仍不含跨局记忆/跨会话延续。
2. **实验管理与晋升闭环**
   - 报告记录代码版本/模型/档位/样本/基线/指标变化；
   - 输出 promote/reject/rollback 建议；
   - 增加 CI/定时飞轮入口；结合 `failure_attribution` 做问题归类。
3. **可选训练**
   - 先积累真实房间与反馈数据资产；
   - 用校准后的 LLM 软评审/人类偏好训练奖励排序器；
   - 数据稳定后再评估 planner/narrator 微调，不先押注训练设施。

## 八、工程收尾

- 保持 `pytest` 全量与 `layers.py check` 回归；
- 文档/验收产物整理索引（本计划、v4、四档飞轮计划、评估修订清单）；
- 每次变更按需提交；未经用户确认不 `git push`；
- 不在仓库外修改任何同级项目；共享资源不清理/不重启。


## 九、P0 进展（2026-12-17）

### 已完成

- P0-1 四档正式基线（真实模型 `deepseek-flash`，每房间独立新库/新房间）：
  - `data/golden/flywheel/v4_story_30.json`（3 房间）；
  - `data/golden/flywheel/v4_story_45.json`（2 房间）；
  - `data/golden/flywheel/v4_story_60.json`（2 房间）；
  - `data/golden/flywheel/v4_story_long.json`（1 房间）；
  - 四档全部 `hard_flywheel_passed=true`、`promotion=promote`、泄露 0、完成率 100%；
  - 新增 `scripts/story_tier_baseline.py` 并支持同档比较/晋升更新。
- P0-2 Agent 独立基线：
  - `data/golden/flywheel/agent_kp.json`：由四档 8 个真实房间切分，`score_avg=1.0`；
  - `data/golden/flywheel/agent_ai_player.json`：1 个含 AI 同伴提议的真实新房间，5 条提议（3 接受 / 2 跳过），`score_avg=0.825`；
  - 新增 `scripts/agent_flywheel_baseline.py` 与 Agent 独立比较/晋升纯函数。
- 真实房间回归中修复：
  - AI 提议 accept/reject 状态未落库（嵌套 dict 原地修改）；
  - `world.change.zone_id` 与公共时钟事件泄露内部节点 id；
  - `scripts/story_flywheel.py` 单房间对比档位基线时缺少 `completion_rate` 导致误报回归。
- 验收记录：`docs/memory/2026-12-17_story_flywheel_p0_baseline_acceptance.md`；
- 回归：全量测试 **878 passed**，分层检查 **PASS**。

### 说明/后续

- 自动对局均选择可用终局路线 `ending_escape`，且未显式形成结论，`conclusion_formation_rate=0`；
- 伏笔超期 warning 仍存在；60/长档生成审查存在 warning；
- KP/AI 玩家反馈样本与角色一致性诊断尚未采集，基线中如实保留 `null/not_collected`；
- 下一阶段按计划进入 P1：反馈入口增强、协同事件采样补齐、消化 8 条真实 LLM 评审问题。

## 十、P1 进展（2026-12-17，已完成）

### 已完成
- P1-1 反馈入口增强：
  - 新增 `app/domain/agent_feedback.py` 原因标签规则表与 `Feedback.comment` 结构化编解码（不改表结构）；
  - `POST /api/v1/feedback/agent-message` 支持 `reason_tags`，新增 `GET /api/v1/feedback/agent-message/reasons`；
  - 前端点击 👍/👎 后可选原因标签 + 一句话备注，保持气泡右下角紧凑样式；
  - 反馈可按 Agent 与原因聚合（`summarize_agent_feedback.by_reason`、飞轮跨房间聚合）。
- P1-2 协同事件采样补齐：
  - 事件补齐：`story.prep.updated`、`room.published/story.finalized` 故事改稿采纳字段、AI 提议 `narrative_seq` 与采纳/跳过状态字段、`action.declared/question.answered` 编辑元数据、`turn.violation`；
  - `summarize_collaboration` 新增 `story_collaboration / ai_proposal_followups / player_collaboration / ask_player / terminal_wait / turn_taking`；
  - 接入 `flywheel_service` 聚合与 `report_markdown`，KP 与 AI 玩家独立 `penalties/rewards` 规则接入归因。
- 消化真实 LLM 评审 8 条问题：
  - NPC 差异化、反派 `antagonist` 实体化、主角 stakes 进入场景简报、关键道具 `key_item_provenance`、物品归属/获取路径、reveal 前 setup（error）、时间锚 `timeline_anchors` 与数字时间校验、单幕信息密度上限；
  - 分层 LLM 提示与 blueprint 字段同步；`tests/test_story_quality_gaps.py` 覆盖确定性拦截/补齐。
- 真实模型验收：
  - `scripts/p1_quality_acceptance.py`，新库 `data/p1_quality_acceptance_20261217d.db`，`deepseek-flash`，分层六阶段全部 ok；
  - 确定性审查 `ok=true`、error 0、warning 0，旧 8 类问题命中 0；真实 LLM 深度评审 `max_tokens=16384` 成功（8 条新软 warning，非旧 8 类）；
  - 验收记录：`docs/memory/2026-12-17_p1_feedback_collab_quality_acceptance.md`；
  - 全量测试 **890 passed**，分层检查 **PASS**（11 层 / 134 模块）。

### 后续
- 按计划进入 P2：LLM 深度评审可选闭环、分层生成缓存/异步/默认策略、长档与实验管理。


## 十一、P2 进展（2026-12-17，已完成）

### 已完成
- LLM 深度评审可选闭环：
  - 默认仍 `STORY_REVIEW_LLM_ENABLED=false`；启用时真实模型默认调用（`max_tokens` 默认 16384，强制 >=8192）；
  - 空正文/解析失败/截断/HTTP 失败只记 `llm.review_failed` warning，不阻断确定性硬门槛；
  - 记录 `llm_issues / initial_llm_issues / soft_review_hints / llm_revision_used / revision_count / revision_diff`；
  - 修订保持核心快照保护，`story_eval_service` 同步暴露闭环字段。
- 分层生成延迟与默认策略：
  - `StageCache` 阶段缓存（stage + 上游哈希 + 请求签名，磁盘持久化；剔除跨房间不稳定用户 id）；
  - 默认策略 `should_use_layered_story`：30 分钟短局确定性 fallback，≥45 分钟长故事或房间 `story_pipeline_llm=true` 用户选择走分层 LLM；
  - `StoryPrefetchService` 异步预生成：等待阶段后台生成，开局按签名等待/复用，`story.finalized` 记录 `prefetch_hit`；
  - `StoryStageLLM.stage_stats` 写入 `pipeline_trace[].llm_fields`，用于观测模型产物对 v4 字段的贡献。
- 实验管理与 CI：
  - `experiment_metadata` 记录代码版本/分支/模型/档位/样本/基线/时间；
  - 晋升判断增加 `recommendation`（promote/reject/rollback）与 `rollback_recommended`；
  - 基线脚本写入 `experiment`，`report_markdown` 输出实验管理章节；
  - 新增 `scripts/flywheel_ci.py` 校验四档与 Agent 基线并输出 rollback 建议。
- 真实模型验收（`scripts/p2_evolution_acceptance.py`，outline 强化后最终复测）：
  - 60 分钟长局后台预生成 230.14s，开局复用 2.91s（`prefetch_hit=true`）；
  - 第二个同请求新房间 6/6 阶段缓存命中，阶段耗时 0.0 ms，开局 3.56s；
  - 真实 LLM 评审闭环 `used=true / llm_revision_used=true / revision_count=1 / core_snapshot_protected=true`，记录 12 条 `revision_diff`；
  - theme/world/characters/outline/scene_cards 必返字段模型返回率全部 1.0（outline 11/11）；
  - 验收记录：`docs/memory/2026-12-17_p2_evolution_acceptance.md`；
- 长档 90 分钟真实新房间观察（`data/golden/eval/p2_story_long_room_20261217.json/.md`）：
  - 20 回合完成率 100%，errors/leaks/tool_failures 0，review warning 0，promotion=promote；
  - 伏笔 4 条回收 3 / 超期 1；RAG 命中 86 / 使用 5（5.8%）；总 token 1,061,207，41 次调用，平均行动延迟 8.66s；
- 回归：全量测试 **902 passed**，分层检查 **PASS**（11 层 / 135 模块）。

### 后续
- `flywheel_ci.py` 接入真实 CI/定时任务；
- 长档继续扩大样本（1–2 房间以上）并观察 RAG 使用率/伏笔回收；
- 生产缓存后端（Redis）与可选训练按规划继续观察。

## 十二、P3 / 后续演进计划（2026-12-17 启动）

> 定位：P0–P2 主线已完成，剩余项从“功能闭环”转入工程化、长档稳定性和数据资产积累。
> 约束不变：真实模型 `deepseek-flash` 验收、mock 仅链路、不静默回退、只读写当前项目、共享 Redis/MySQL 只连接不清理、未经确认不 push。

### P3-1 飞轮 CI / 定时入口接入
- 把 `scripts/flywheel_ci.py` 接入 `.github/workflows/ci.yml`：
  - push/PR 与每日定时（schedule）执行基线校验；
  - 校验四档故事与 KP/AI 玩家 Agent 基线硬门槛、mock 标记、experiment 元数据漂移；
  - 失败或建议 rollback 时 CI 非零退出。
- 验收：workflow 配置存在、本地 `flywheel_ci.py` 返回 0 且 CI 状态为 pass。

### P3-2 分层缓存 Redis 后端与预生成持久化
- `StageCache` 支持可插拔后端：`file`（默认）/`redis`（可选），配置：
  - `STORY_PIPELINE_CACHE_BACKEND=file|redis`
  - `STORY_PIPELINE_CACHE_REDIS_URL`
  - `STORY_PIPELINE_CACHE_TTL_SECONDS`
- Redis 后端失败不阻断生成（缓存 miss 语义），但配置错误/连接失败需可观测；
- 预生成结果与任务状态可扩展为持久化存储（本阶段先完成缓存后端抽象与 Redis 实现，进程内预生成保留为默认快速路径）。
- 验收：Redis 后端单元测试用注入客户端验证读写/TTL/失效/异常降级；本地 file 模式回归不变。

### P3-3 长档扩展与 RAG 使用率优化
- 针对长档新房间 RAG 实际使用率偏低（5/86 = 5.8%）：
  - 在系统提示中显式增加“过去事件证据检索（参考）”段，要求模型在相关时引用具体记忆细节并保持与当前事实一致；
  - 调整/强化检索证据呈现（避免重复注入到 user_context 造成预算浪费）；
  - 指标保留 `rag_hits / rag_injected / rag_used / rag_used_rate`。
- 验收：新增 prompt 单元测试；真实模型新房间对比 RAG 使用率，长档样本继续观察（已有 P0 + P2 共 2 个 90 分钟真实房间）。

### P3-4 数据资产导出与可选训练准备
- 新增数据导出脚本（只读本地库）：导出反馈记录（含原因标签/备注）、房间核心事件摘要、协同与飞轮指标，作为后续偏好数据资产；
- 明确不做：尚未达到样本量前不训练奖励排序器/不微调模型；
- 验收：导出脚本只读输出 JSONL/JSON、不修改房间数据；含脱敏字段说明。

### 工程收尾
- 每次变更保持 `pytest` 全量 + `layers.py check`；
- 验收记录与交接文档同步更新；未经用户确认不 `git push`。

## 十三、P3 首轮进展（2026-12-17）

- P3-1 已接入 `.github/workflows/ci.yml`：push/PR + 每日定时 + `flywheel_ci.py` 基线校验步骤；
- P3-2 已实现 `RedisStageCache` / `build_stage_cache` 与配置（file 默认、memory/redis 可选，前缀 `trpg-agent:story_pipeline:` + TTL + 异常降级），单测用注入客户端覆盖，未连接共享 Redis；
- P3-3 已新增 system prompt 检索证据段并从 user_context 去重；GM 非回指检索过滤低价值 `action.declared` 行动回声；
  - 过滤前 45 分钟房间：完成率 100%、审查 0 warning、硬门槛 pass，严格 RAG 使用率 3/85=3.5%；
  - 过滤后第二轮 45 分钟新房间：18 回合、完成率 100%、审查 0 warning、硬门槛 pass，RAG 命中 56 / 注入 42 / 使用 16 = **28.6%**（对比 P0 同档 6.9%）；单样本仍需扩样确认；
- P3-3 追加：过滤后 90 分钟长档新房间 `p3_story_long_room_20261217.json` 24 回合通过，RAG 使用 39/93=41.9%（过滤前长档 5.8%）；硬门槛 pass / promote；
- RAG 使用判定升级为“确定性关键词/短语 + embedding 语义判定”混合：新增 `rag_usage_service.py`、快照/飞轮/评测分项指标；真实 45 分钟新房间 `p3_rag_hybrid_room_20261217.json` RAG 使用 42/70=60.0%（词面 20 + 语义 22），审查 0 warning、promote；
- 语义判定延迟优化：默认 `RAG_USAGE_SEMANTIC_DEFERRED=true`，行动当轮只做词面判定，快照/报告读取时通过 `backfill_pending_rag_semantics` 批量补齐并回写；`p3_rag_deferred_room_20261217.json` 16 回合通过，RAG 28/47=59.6%（词面 14 + 语义 14），行动路径零 embedding 调用；
- P3-4 已新增只读数据导出服务与脚本（反馈 + 房间摘要 + 事件计数 + 协同指标，支持 `--all-rooms`），真实库导出 `data/golden/dataset/p3_feedback_20261217/`；
- 验收记录：`docs/memory/2026-12-17_p3_engineering_acceptance.md`；
- 回归：全量测试 **910 passed**，分层检查 **PASS**（11 层 / 137 模块）。

## 十四、P4 / CoC 打磨与多人 / AI KP 验收计划（2026-12-17 启动）

> 目标：后续主线聚焦 CoC，把“可玩”打磨到“多人与 AI 辅助 KP 可稳定验收”的产品完成度；DnD/custom 暂不扩功能，只保留平台共用能力。
> 纪律不变：真实 `deepseek-flash` 验收、mock 仅测试链路、不静默回退、只读写当前项目、共享资源只连接不清理、未经确认不 push。

### P4-1 AI 辅助 KP 升级（优先）
- 现状：`gm_assist` 仅确定性拼接当前节点/后续节点/线索/暗线/角色资料，无真实模型顾问能力。
- 目标：
  - 增加真实 LLM KP 顾问路径（可配置开关与模型/token 预算），提供 2–4 条可执行建议（NPC 扮演、线索引导、节奏、风险/后果、备选分支）；
  - 严格知识边界：只读 KP 可看的节点/线索/NPC 动机/暗线线程/`story_injection=kp` 角色资料；narrator 知道的内容不自动等于玩家可见；
  - LLM 失败/空返回时显式标注规则摘要降级并记录错误，不伪装成模型建议；
  - 事件 `gm.assist` 记录 `from=llm_kp_assist|story_assist|story_assist_fallback`、usage 与错误，继续沿用 `assist_seq` 采纳率与 KP 反馈。
- 验收：单测覆盖确定性/真实路径/失败降级/知识边界；真实模型人类 KP 房间至少 1 次真实辅助调用并检查建议质量与采纳链路。

### P4-2 CoC 多人 + AI 辅助 KP 真实模型验收
- 场景：
  1. 人类 KP + AI 辅助 + 2 名真人玩家（CoC 预设/生成模组）；
  2. AI 主持 + 2 名真人玩家 + 可选 AI 同伴（轮转、不抢话、不代答）；
  3. 分头场景/私密线索/暗线隔离回归。
- 指标：完成率、泄露 0、轮转违规、AI 同伴越权、`gm_assist` 采纳率、KP 反馈原因、RAG/语义使用、延迟与 token。
- 验收：真实模型新房间结果 + 逐回合检查 GM/KP 建议与玩家可见内容。

### P4-3 CoC 规则缺口清点与补齐
- 对照 CoC 7e 常用规则核对：技能/对抗、战斗（格斗/射击/闪避/伤害/重伤）、理智与疯狂（已部分有）、幸运/消耗、成长与检定加值、推骰/孤注一掷（按产品取舍）；
- 产出缺口清单与优先级，不一次性重写规则层。

### P4-4 CoC 模组库与内容深度
- 目标每档（30/45/60）3–5 个可用于真实房间的 CoC 模组；
- 重点补：线索具体性、NPC 差异化、反派实体化、时间锚、单幕密度、伏笔 setup/payoff。

### P4-5 共享 Redis 实连与预生成持久化
- 需先确认 `RESOURCES.md` 中 `trpg-agent:` 前缀/DB 登记与授权，再验证 `RedisStageCache` 真连；
- 预生成任务状态持久化（Redis/数据库任务表）与多实例互斥。

### 工程收尾
- 保持 `pytest` 全量 + `layers.py check`；验收记录/交接文档同步；未经确认不 push。

## 十五、P4-1 进展（2026-12-17，已完成首版）

- AI 辅助 KP 升级为真实模型顾问：
  - 新增配置 `GM_ASSIST_LLM_ENABLED / GM_ASSIST_MODEL / GM_ASSIST_MAX_TOKENS / GM_ASSIST_HISTORY_LIMIT`；
  - `phase=gm_assist` 提示词输出 2–4 条可执行建议，限制不替玩家决定、不公开 KP 机密、不复述内部 ID；
  - `gm_assist` 事务外调用 LLM，组装当前节点/线索/NPC/暗线/kp 资料/最近叙事/会话历史上下文；
  - 失败/空返回显式标记 `story_assist_fallback` + `llm_error`，mock 测试保留规则摘要；
  - 事件记录 `from/usage`，采纳率与 KP 反馈链路保持兼容；前端标签“KP 助手”。
- 真实模型验收（`scripts/coc_kp_assist_acceptance.py`，新库 `data/coc_kp_assist_acceptance_20261217.db`，CoC7e 黑鸦堡，人类 KP + 1 玩家）：
  - `source=llm_kp_assist`，耗时 3.42s，tokens 4051，事件 dm/dm；
  - 采纳率 1/1=1.0，KP 反馈 `agent:kp_agent:gm-assist-18` score 5 + `helpful`；
  - 产物：`data/golden/eval/coc_kp_assist_acceptance_20261217.json`；
  - 验收记录：`docs/memory/2026-12-17_p4_coc_polish_acceptance.md`；
- 回归：全量测试 **913 passed**，分层检查 **PASS**（11 层 / 137 模块）。

### 下一步
- P4-2：CoC 多人 + AI 辅助 KP 真实模型验收（2–4 人，分头/暗线/轮转）；
- P4-3/P4-4：CoC 规则缺口清点与模组库扩充；
- P4-5：Redis 前缀登记确认后实连与预生成持久化。

## 十六、P4-2 进展（2026-12-17，已完成首版）

- CoC DM/GM 称呼统一为 KP：
  - 新增 `app/domain/mode_labels.py`；消息角色、系统提示词、检索 role、GM 辅助/故事筹备/房间错误提示、角色卡暗线标签、Agent 登记名称、前端消息/助手标题均按模式输出 KP/DM/GM；
  - CoC system prompt 不再包含 GM/DM 字样；前端兼容旧 `GM` / `GM 密语` 角色；
- CoC 多人 + AI 辅助 KP 真实验收（`scripts/coc_multiplayer_acceptance.py`，新库 `data/coc_multiplayer_acceptance_20261217.db`）：
  - 场景 A 人类 KP + 2 玩家 + AI 辅助：越序 `NOT_YOUR_TURN` + `turn.violation` 记录；两位玩家真实行动无错误；AI 辅助 `llm_kp_assist` 采纳率 1.0；玩家消息角色仅 `KP / KP 密语`；
  - 场景 B AI 主持 + 2 玩家 + AI 同伴：两位玩家行动无错误，AI 同伴提议 1 条、房主采纳后执行，无直接越权；
  - 产物：`data/golden/eval/coc_multiplayer_acceptance_20261217.json`；
- P4-2 补充分头/私密/暗线隔离真实验收（`scripts/coc_isolation_acceptance.py`，新库 `data/coc_isolation_acceptance_20261217.db`）：
  - solo 行动不推进共享节点，其他玩家视图/事件不可见；
  - 暗线线程 gm.message 仅所属玩家可见，暗线原文不进入他人事件与上下文；
  - 修复 `ContextService.build` 未传 actor 时按 viewer_profile_id 解析角色卡，避免误用他人角色卡导致 secret_line 跨玩家进入上下文；
  - 产物：`data/golden/eval/coc_isolation_acceptance_20261217.json`；
- 回归：全量测试 **914 passed**，分层检查 **PASS**（11 层 / 138 模块）。

### 下一步
- P4-3 已完成缺口清点并按用户确认修正：`docs/memory/2026-12-17_coc_rules_gap_inventory.md`；花幸运/推骰、简化回合制战斗、重伤/濒死/急救链已实现并完成真实模型验收（`data/golden/eval/coc_rules_acceptance_20261217.json`、`data/golden/eval/coc_combat_acceptance_20261217.json`）；通用战斗状态机 `app/domain/combat.py` 为后续 DnD 复用保留接口；护甲减伤按用户要求不做；职业仅为代号/属性优先，疯狂已有表数据与触发、运行时持续/恢复待确认口径；
- P0-5 疯狂运行时持续/恢复已补齐并真实模型验收（短暂疯狂世界时钟到期 + `coc_psychoanalysis` 长期疯狂/SAN 恢复；`data/golden/eval/coc_madness_acceptance_20261217.json`）；P0-1/2/3/4 均已完成；
- **故事 Agent 拆分首版（2026-12-17）**：已拆为故事生成 Agent（L4，`story.generator`）与对局主持 Agent（L5，`gm.*`），飞轮拆分为生成质量 `story_agent`（`agent_story.json`）与交互体验 `host_agent`（`agent_host.json`）；详细阶段计划、基线与回退方式见 `docs/memory/2026-12-17_story_agent_split_evolution_plan.md`；
- 下一优先级：故事 Agent 拆分阶段 2+（StoryPackage 契约、配置隔离、GameService 主持职责拆分）与 P4-4 CoC 模组库扩充（30/45/60 分钟档位）、P4-5 Redis 前缀授权后实连；
- P4-2 可再补 AI 主持建议抽查与更多分头/暗线组合。