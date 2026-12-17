# 2026-12-17 P3 首轮验收：CI 飞轮入口、Redis 缓存后端、RAG 提示与数据资产导出

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md` 第十二节（P3）。  
> 回归：全量测试 **910 passed**；分层检查 **PASS**（11 层 / 137 app 模块 / 0 未归属）。

## 一、P3-1 飞轮 CI / 定时入口
- 更新 `.github/workflows/ci.yml`：
  - 保留 push / pull_request，新增每日定时 `schedule`（UTC 02:00）与 `workflow_dispatch`；
  - 新增步骤 `python scripts/flywheel_ci.py --json-out data/golden/eval/flywheel_ci_latest.json`，校验四档故事与 KP/AI 玩家 Agent 基线。
- 本地执行 `flywheel_ci.py`：`ci_status=pass`，六个基线 `recommendation=promote`；旧基线因缺少 `experiment` 元数据标记为 `warn`（不阻断），新生成基线与后续扩展均带元数据。

## 二、P3-2 分层缓存 Redis 后端
- `app/application/story_pipeline_service.py`：
  - 新增 `RedisStageCache`（强制 key 前缀 `trpg-agent:story_pipeline:`，支持 TTL，禁止 `KEYS *` 等扫描命令）；
  - 缓存读写异常降级为 miss（`last_error` 可观测），不阻断真实生成；
  - 新增 `build_stage_cache(...)` 工厂：`file`（默认）/`memory`/`redis`，未知后端回退 file。
- 配置新增：`STORY_PIPELINE_CACHE_BACKEND`、`STORY_PIPELINE_CACHE_REDIS_URL`、`STORY_PIPELINE_CACHE_REDIS_PREFIX`、`STORY_PIPELINE_CACHE_TTL_SECONDS`。
- `requirements.txt` 增加 `redis>=5.0,<6.0`；本地测试用注入 FakeRedis 覆盖读写/TTL/前缀/异常降级，未连接共享 Redis、未执行任何清理命令。
- 范围说明：本阶段先完成缓存后端抽象与 Redis 实现；预生成仍为进程内线程快速路径，持久化队列留待后续。

## 三、P3-3 长档扩展与 RAG 使用率
- RAG 提示优化：
  - `openai_compat.build_system_prompt_with_sections` 新增 `_render_retrieval_evidence` 段（【过去事件证据检索（参考）】），显式要求相关时自然借鉴具体人物/物件/地点/措辞，不提前揭示未发现真相；
  - `_user_context` 移除顶层 `retrieval`，避免与 system 段重复占用 token；
  - 真实房间快照确认 `prompt_sections.system.retrieval` 生效（plan 215 / narrate 136 tokens）。
- 真实模型 45 分钟新房间验证（`scripts/story_tier_baseline.py --tier story_45 --rooms 1 --out data/golden/eval/p3_rag_room_20261217.json`）：
  - 20 回合、完成率 100%、`ending_escape`、errors/llm_fallbacks/tool_failures/泄露均为 0；
  - 确定性审查 `ok=true / warning=0`，必需事实召回 1.0，线索可见性 1.0；
  - 伏笔 3 回收 / 1 超期；总 token 964,873，LLM 调用 41 次，平均行动延迟 8.68s；
  - RAG：命中 85 / 注入 33 / 使用 3（3.5%，来源 keyword 82 / recent 2 / vector 1）；
  - 硬门槛通过，`promotion=promote`。
- 检索去噪改进：GM 非回指检索排除 `action.declared` 玩家行动声明事件（自动/模板化行动文本会反复挤占检索名额；最近行动仍在 messages 中，明确回指过去时保留）。
- 第二轮 45 分钟真实新房间验证（`p3_rag_room2_20261217.json`，过滤后）：
  - 18 回合、完成率 100%、`ending_escape`、errors/llm_fallbacks/tool_failures/泄露均为 0，审查 0 warning，硬门槛 pass / promote；
  - 伏笔 3 回收 / 1 超期；总 token 781,002，LLM 调用 37 次，平均行动延迟 8.73s；
  - **RAG：命中 56 / 注入 42 / 使用 16（28.6%）**，来源 keyword 49 / recent 2 / single_char 4 / vector 1；
  - 对比：P0 `story_45` 基线 6.9%、过滤前 3.5%（3/85），去噪后同档单房间显著提升。
- 说明：两轮 45 分钟房间均为单样本，方差存在；当前结论是“过滤低价值行动回声 + 明确检索提示”有效，后续继续扩大样本并用语义级使用判定交叉验证。
- 长档样本（过滤后新增 90 分钟房间 `p3_story_long_room_20261217.json`）：
  - 24 回合完成率 100%，`ending_escape`，errors/llm_errors/llm_fallbacks/tool_failures/泄露均为 0；
  - 确定性审查 `ok=true / warning=1`，必需事实召回 1.0，线索可见性 1.0；
  - 伏笔 4 条回收 3 / 超期 1，结论形成率 0（自动行动特征）；
  - **RAG：命中 93 / 注入 78 / 使用 39（41.9%）**（对比过滤前 90 分钟房间 5.8%）；
  - 总 token 1,258,194，LLM 调用 49 次，平均行动延迟 8.53s；
  - 硬门槛通过，`promotion=promote / score=1.0`。
  - 至此 90 分钟真实长档累计 3 个样本（P0 基线 1、过滤前 1、过滤后 1），过滤后两个样本 RAG 使用率 28.6% / 41.9%。

### RAG 使用判定升级：确定性关键词/短语 + 语义判定
- 新增 `app/application/rag_usage_service.py`：
  - 词面级（确定性）：保持原 bigram/trigram 指标口径；
  - 语义级：对词面未命中的检索项批量调用 OpenAI 兼容 embedding（默认阈值 0.60，带进程内 LRU 缓存），余弦相似度达到阈值记语义使用；
  - 语义判定失败只记 `semantic_status=failed` 并保留词面命中，不阻断主流程；mock 测试自动跳过语义（注入 embedder 的单测覆盖语义逻辑）。
- 快照新增字段：`rag_lexical_used_count / rag_semantic_used_count / rag_used_match_types / rag_semantic_status / rag_semantic_threshold`；
- 飞轮与评测汇总新增 `rag_lexical_used / rag_semantic_used / rag_semantic_status` 并写入报告；
- 真实模型 45 分钟新房间验证（`p3_rag_hybrid_room_20261217.json`）：
  - 20 回合完成率 100%，errors/fallbacks/tool_failures/泄露 0，审查 0 warning，硬门槛 pass / promote；
  - RAG：命中 70 / 注入 53 / 使用 42 = **60.0%**，其中词面 20 + 语义 22，`semantic_status={'ok': 21}`；
  - 平均行动延迟 10.87s（当时语义 embedding 同步调用，增加约 2s）。
- 延迟优化（延迟判定）：
  - 新增 `RAG_USAGE_SEMANTIC_DEFERRED=true`（默认）：行动当轮只做确定性词面判定并标记 `rag_semantic_status=pending`，不调用 embedding；
  - 快照读取/评测/报告/脚本通过 `backfill_pending_rag_semantics` 批量补齐语义判定并回写快照；失败只记 failed，不阻断；
  - 单元测试断言 `DebugSnapshotService.record` 在延迟模式下不调用 embedder 且幂等补齐。
- 延迟判定真实模型 45 分钟新房间验证（`p3_rag_deferred_room_20261217.json`）：
  - 16 回合完成率 100%，errors/fallbacks/tool_failures/泄露 0，审查 0 warning，硬门槛 pass / promote；
  - RAG：命中 47 / 注入 31 / 使用 28 = **59.6%**（词面 14 + 语义 14，`semantic_status={'ok': 17}`）；
  - 平均行动延迟 10.22s（同步样本 10.87s，真实 LLM 延迟存在波动；代码层面行动路径已不再触发 embedding，语义补齐发生在读取/报告阶段）。

## 四、P3-4 数据资产导出
- 新增 `app/application/dataset_export_service.py`（L8）与 `scripts/export_feedback_dataset.py`：
  - 只读数据库导出 `feedback.jsonl`（含 agent_type/rating/reason_tags/note）与 `rooms.jsonl`（房间元数据、评审状态、反馈按 Agent/原因聚合、事件类型计数、状态摘要与协同采样指标）；
  - 支持 `--room-id` 与 `--all-rooms`；不修改房间、事件或反馈表；不额外采集秘密原文；
  - 未开始奖励排序器/模型微调，仅建立数据资产入口。
- 真实验收库执行：`DATABASE_URL=sqlite:///./data/p1_quality_acceptance_20261217d.db` 导出到 `data/golden/dataset/p3_feedback_20261217/`，成功导出 1 条带原因标签的反馈与带事件计数/协同指标的 1 个房间摘要。

## 五、后续
- 观察 Redis 后端在多实例/共享 Redis 的实际部署（当前仅单测注入验证）；
- RAG 继续优化：扩大 45/60/长档样本，观察 28.6% 使用率是否稳定，并评估语义级使用判定；
- 继续积累真实反馈/人工盲评数据后，再评估奖励排序器训练。
