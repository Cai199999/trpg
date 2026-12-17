# 2026-12-17 P3 首轮验收：CI 飞轮入口、Redis 缓存后端、RAG 提示与数据资产导出

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md` 第十二节（P3）。  
> 回归：全量测试 **906 passed**；分层检查 **PASS**（11 层 / 136 app 模块 / 0 未归属）。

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
- 结论（如实记录）：本次单房间样本的严格短语级 `rag_used_rate` 未提升（对比 P0 `story_45` 基线 6.9%）。检索段已真实进入 prompt，但多数注入项来自前序行动/叙事复述，模型倾向于改写而非复用短语，且单样本方差大；后续需继续从检索排序/去噪与语义级使用判定优化，不把当前结果包装成已显著提升。
- 长档样本：已有 P0 `story_long` 1 房间 + P2/P3 期间 90 分钟新房间 1 个（`p2_story_long_room_20261217.json`），共 2 个 90 分钟真实房间观察。

## 四、P3-4 数据资产导出
- 新增 `app/application/dataset_export_service.py`（L8）与 `scripts/export_feedback_dataset.py`：
  - 只读数据库导出 `feedback.jsonl`（含 agent_type/rating/reason_tags/note）与 `rooms.jsonl`（房间元数据、评审状态、反馈按 Agent/原因聚合）；
  - 不修改房间、事件或反馈表；不额外采集秘密原文；
  - 未开始奖励排序器/模型微调，仅建立数据资产入口。
- 真实验收库执行：`DATABASE_URL=sqlite:///./data/p1_quality_acceptance_20261217d.db` 导出到 `data/golden/dataset/p3_feedback_20261217/`，成功导出 1 条带原因标签的反馈与 1 个房间摘要。

## 五、后续
- 观察 Redis 后端在多实例/共享 Redis 的实际部署（当前仅单测注入验证）；
- RAG 继续优化：减少重复/低价值检索注入、改进排序，保留严格指标并增加多房间样本；
- 继续积累真实反馈/人工盲评数据后，再评估奖励排序器训练。
