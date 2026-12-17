# 2026-12-17 P2 演进验收：LLM 评审闭环、阶段缓存、异步预生成与实验管理

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md`（P2 / P2·F3）。  
> 验收模型：真实 `deepseek-flash`（`LLM_PROVIDER=openai_compatible`，非 mock，无静默回退）。  
> 回归：全量测试 **902 passed**；分层检查 **PASS**（11 层 / 135 app 模块 / 0 未归属）。

## 一、P2-1 LLM 深度评审可选闭环

- 配置（默认仍关闭）：
  - `STORY_REVIEW_LLM_ENABLED=false`；
  - 新增 `STORY_REVIEW_LLM_MODEL`、`STORY_REVIEW_LLM_MAX_TOKENS`（默认 16384，真实调用强制 ≥8192）、`STORY_REVIEW_LLM_TIMEOUT_SECONDS`。
- 默认真实调用与失败语义：
  - `review_story` / `review_and_revise_story` 在启用且未注入 callable 时调用 OpenAI 兼容接口（`default_llm_review_call`）；
  - 空正文、非 JSON、截断、HTTP 失败均转为 `llm.review_failed` **warning**，不阻断确定性硬门槛；
  - 启用但缺少真实模型配置时记录 `llm.review_unavailable` warning。
- 评审闭环字段：
  - `llm_review_used / llm_review_status / llm_review_model`；
  - `llm_issues`、`initial_llm_issues`、`soft_review_hints`；
  - `revision_count`、`llm_revision_used`、`revision_diff`（每次修订记录 `changed_keys` 与 before/after 截断 diff）；
  - 修订仍受 `_core_snapshot` 保护，禁止改写核心事实/拓扑/NPC 硬信息。
- `story_eval_service` 输出同步包含 `llm_review_status / llm_issues / revision_diff`。

## 二、P2-2 分层 LLM 延迟与默认策略

### 1. 阶段缓存
- `StageCache`：key = `stage + 上游产物哈希 + 请求签名`，支持内存与 JSON 磁盘持久化、容量上限与损坏文件容错；
- 请求签名只包含语义请求字段（adventure/party 公开摘要/tags/ruleset/difficulty/duration/story_brief/model/available_tools），剔除跨房间不稳定的 `profile_id/member_id`；
- 命中缓存时 trace 记录 `cache_hit=true / attempts=0 / elapsed_ms=0`，上游阶段产物变化或请求签名变化会自动失效；
- 配置：`STORY_PIPELINE_CACHE_ENABLED=true`、`STORY_PIPELINE_CACHE_PATH`、`STORY_PIPELINE_CACHE_MAX_ENTRIES`；测试注入 `llm_call` 时默认不落盘。

### 2. 默认策略
- `should_use_layered_story(duration_min, user_choice=...)`：
  - 全局开关关闭/非真实模型：确定性 fallback；
  - 默认仅 **长故事（≥45 分钟）** 走分层 LLM，30 分钟短局继续确定性 fallback；
  - 房间级 `story_pipeline_llm=true/false`（API 与 `RoomCreateSpec` 新增字段）支持用户显式覆盖；
  - `STORY_PIPELINE_LLM_SHORT_STORY_OVERRIDE` 仅用于验收强制短局走分层。

### 3. 异步预生成
- 新增 `app/application/story_prefetch_service.py`：进程内后台线程池按房间与请求签名预生成正式故事；
- `RoomService.set_ready` 在等待阶段触发 `GameService.maybe_prefetch_generated_story`；
- 开局 `_finalize_generated_story` 按同一签名等待/复用预生成结果，事件 `story.finalized` 记录 `prefetch_hit / prefetch_status`；
- 预生成失败不伪造结果，开局会同步重试并如实报错。

### 4. 模型产物字段观测与 outline 强化
- `StoryStageLLM.stage_stats` 记录每阶段模型 `returned_fields / fallback_fields / merged_fields / required_returned / required_returned_rate`，写入 blueprint `pipeline_trace[].llm_fields`；
- outline 阶段增加紧凑完整输出要求（必须返回 case_facts/gm_truth/key_nodes/clues/conclusions/endings/event_graph/foreshadowing_records/plan/timeline_anchors 等核心字段，并给出精简 schema 与节点数范围）；
- 新增 `STORY_PIPELINE_OUTLINE_MAX_TOKENS=32768`（仅 outline 阶段，避免 reasoning + 长 JSON 触发 `finish_reason=length`）；
- `normalize_generated_outline` 增强紧凑模型输出兼容：`beats_required` 列表/字符串归一、自由文本 `pressure` 归一、中文能力标签映射、空 links 线性回退、`plant_node/payoff_node/advance_nodes` 伏笔字段归一、字符串 guidance/sequence values 归一。

## 三、实验管理与长档

- `experiment_metadata()` 记录代码版本/分支/dirty/模型/档位/样本/基线路径/UTC 时间/Python 版本；
- `promotion_decision` 与 `agent_promotion_decision` 保留 `decision` 并新增 `recommendation`（promote/reject/rollback）与 `rollback_recommended`；
- 四档与 Agent 基线脚本报告写入 `experiment`；`report_markdown` 增加“实验管理与晋升建议”章节；
- 新增 `scripts/flywheel_ci.py`：校验四档 + Agent 基线硬门槛/mock/元数据漂移，输出 CI 状态与 rollback 建议；
- `story_long` 档位与 90+ 分钟真实基线沿用 P0 已固化的 `v4_story_long.json`；本轮未额外重跑超长长档。

## 四、真实模型验收（`scripts/p2_evolution_acceptance.py`）

- 环境：全新 SQLite `data/p2_evolution_acceptance_20261217d.db`；`STORY_PIPELINE_LLM_ENABLED=true`；独立阶段缓存 `data/cache/p2_acceptance_20261217.json`；`deepseek-flash`。
- 默认策略：
  - 30 分钟短局 `maybe_prefetch` 返回 `scheduled=false / reason=policy_deterministic`；
  - 60 分钟长局 `maybe_prefetch` 返回 `scheduled=true`。
- 异步预生成（outline 强化后最终复测，库 `..._20261217i.db`）：
  - 预生成状态 `done`，后台耗时 **230.14s**；
  - 开局等待/复用预生成结果：`prefetch_hit=true / prefetch_status=hit`，开局总耗时 **2.91s**。
- 阶段缓存（第二个同请求新房间）：
  - 6/6 阶段 `cache_hit=true`，阶段总耗时 **0.0 ms**（首房间阶段总耗时 230027.0 ms），开局总耗时 **3.56s**；
  - 第二房间确定性审查 `ok=true / error=0 / warning=1`，故事深度与规划一致性通过。
- 模型字段观测（强化后）：
  - theme 5/5、world 2/2、characters 3/3、outline 11/11、scene_cards 1/1 必返字段全部由模型返回，`required_returned_rate=1.0`；
  - outline 阶段真实模型返回 `case_facts / gm_truth / key_nodes(8) / clues(12) / conclusions / endings / event_graph / desire_conflict_events / foreshadowing_records / foreshadowing_plan / timeline_anchors`，首房间确定性审查 `ok=true / error=0 / warning=1`。
- LLM 评审闭环（真实 `deepseek-flash`，`max_tokens=16384`）：
  - `review_and_revise_story(use_llm=True, max_revisions=1)`：`llm_review_used=true`、`llm_revision_used=true`、`revision_count=1`；
  - 初始 8 条 LLM 软 warning，修订后主题/角色文案更新并记录 12 条 before/after `revision_diff`；
  - `core_snapshot_protected=true`、确定性 `ok=true`，耗时 66.2s；修订后仍有新的 8 条 LLM 软 warning，作为下一轮提示/模板优化输入。
- 产物：`data/golden/eval/p2_evolution_acceptance_20261217.json`。

## 五、长档 90 分钟真实新房间观察（P2/F3）

- 脚本：`scripts/story_tier_baseline.py --tier story_long --rooms 1 --out data/golden/eval/p2_story_long_room_20261217.json`；
- 真实 `deepseek-flash`，90 分钟档，独立新库/新房间，自动完成 20 回合：
  - 完成率 100%，结局 `ending_escape`；`errors=0 / llm_errors=0 / llm_fallbacks=0 / tool_failures=0`，泄露 0；
  - 故事审查 `ok=true / error=0 / warning=0`，必需事实召回 1.0，线索来源可见性 1.0，规划一致性通过，事件图 orphan 0；
  - 伏笔：4 条中已回收 3，超期 1，未回收率 0.25；
  - 结论形成率 0（自动行动未显式提交结论，沿用基线特征）；
  - token 消耗：总 1,061,207（prompt 1,049,726 / completion 11,481），LLM 调用 41 次，总 LLM 延迟 89.5s，平均行动延迟 8.66s；
  - RAG：命中 86 / 注入 33 / 实际使用 5（使用率 5.8%，来源 keyword 81 / recent 1 / single_char 4）；
  - 协同：人类行动 20，轮转违规 0，AI 违规 0，`ask_player` 0，无反馈/编辑样本；
  - 硬门槛通过，`promotion=promote`、`score=1.0`，产物 `data/golden/eval/p2_story_long_room_20261217.json/.md`。

## 六、遗留与后续

- 可选训练按计划先积累真实房间与反馈数据，再评估奖励排序器/微调；
- `scripts/flywheel_ci.py` 已就绪，尚未接入真实 CI 流水线/定时任务；
- 阶段缓存为本地 JSON 文件，跨进程并发写仅做原子替换，生产可迁移到 Redis；
- 预生成为进程内后台线程，服务重启后开局会同步生成。
