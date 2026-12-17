# 2026-12-17 P2 演进验收：LLM 评审闭环、阶段缓存、异步预生成与实验管理

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md`（P2 / P2·F3）。  
> 验收模型：真实 `deepseek-flash`（`LLM_PROVIDER=openai_compatible`，非 mock，无静默回退）。  
> 回归：全量测试 **898 passed**；分层检查 **PASS**（11 层 / 135 app 模块 / 0 未归属）。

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

### 4. 模型产物字段观测
- `StoryStageLLM.stage_stats` 记录每阶段模型 `returned_fields / fallback_fields / merged_fields`，写入 blueprint `pipeline_trace[].llm_fields`。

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
- 异步预生成：
  - 预生成状态 `done`，后台耗时 **176.7s**；
  - 开局等待/复用预生成结果：`prefetch_hit=true / prefetch_status=hit`，开局总耗时 **5.11s**。
- 阶段缓存（第二个同请求新房间）：
  - 6/6 阶段 `cache_hit=true`，阶段总耗时 **0.0 ms**（首房间阶段总耗时 176520.4 ms），开局总耗时 **3.27s**；
  - 第二房间确定性审查 `ok=true / error=0 / warning=1`，故事深度与规划一致性通过。
- 模型字段观测：theme/world/characters/scene_cards 等阶段模型返回主要 v4 字段（完整 `llm_fields` 见验收 JSON）；outline 模型返回 `foreshadowing_records / foreshadowing_plan / timeline_anchors / consistency_check` 等 v4 字段，其他大纲字段仍由 fallback 提供，后续可继续强化 outline prompt 的输出占比。
- LLM 评审闭环（真实 `deepseek-flash`，`max_tokens=16384`）：
  - `review_and_revise_story(use_llm=True, max_revisions=1)`：`llm_review_used=true`、`llm_revision_used=true`、`revision_count=1`；
  - 初始 8 条 LLM 软 warning，修订后主题/角色文案更新并记录 12 条 before/after `revision_diff`；
  - `core_snapshot_protected=true`、确定性 `ok=true`，耗时 66.2s；修订后仍有新的 8 条 LLM 软 warning，作为下一轮提示/模板优化输入。
- 产物：`data/golden/eval/p2_evolution_acceptance_20261217.json`。

## 五、遗留与后续

- outline 阶段模型输出字段占比仍需加强；长档 90–120 分钟与可选训练按计划留待后续；
- 阶段缓存为本地 JSON 文件，跨进程并发写仅做原子替换，生产可迁移到 Redis；
- 预生成为进程内后台线程，服务重启后开局会同步生成。
