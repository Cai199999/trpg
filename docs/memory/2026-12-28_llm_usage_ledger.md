# 统一 LLM 用量账本（2026-12-28）

> 目标：平台此前只有对局 `interaction_event` 与角色 Agent `character_agent_trace`
> 记录 token；故事生成/修订/评测、标题、道具、AI 玩家、暗线、embedding 等真实模型
> 调用都没有持久化用量。本次补齐所有 LLM / Embedding 调用的统一账本与查询入口。

## 1. 新增数据结构与迁移

- 迁移 `0036_llm_usage_records`：表 `llm_usage_record`
  - 归属字段：`provider`、`purpose`、`model`、`room_id`、`profile_id`、
    `ref_type`、`ref_id`、`metadata_json`（含上下文与 `raw_usage`）；
  - 用量字段：`prompt_tokens`、`completion_tokens`、`total_tokens`、
    `reasoning_tokens`、`cost_usd`（按配置单价估算）、`latency_ms`；
  - 索引：创建时间、`(purpose, created_at)`、`(ref_type, ref_id)`、房间、模型。
- ORM：`LlmUsageRecord`。

## 2. 统一记录服务

`app/application/llm_usage_service.py`：

- `normalize_llm_usage`：兼容 `prompt_tokens/completion_tokens/total_tokens`、
  `input_tokens/output_tokens`、嵌套 `completion_tokens_details.reasoning_tokens`；
  估算成本；无 usage（如 mock）不落账；
- `llm_usage_context`（ContextVar）：嵌套附加来源归属与 metadata，深层调用自动携带；
  回归运行绑定 `ref_type=narrative_regression_run` / `ref_id=run_id` + 用例/样本 metadata；
- `record_llm_usage`：写记录。**旁路观测，不影响业务**：
  - 当前线程无活跃 `db_session`：独立短会话直接提交；
  - 当前线程已有 `db_session`：先入线程本地缓冲，`db_session` 提交前在**保存点**
    (`begin_nested`) 内并入同一事务，失败只回滚保存点，避免 SQLite 读写连接互锁
    或观测表异常破坏业务事务；
- `summarize_llm_usage`：按 ref/purpose/provider/model/room/since/metadata 汇总，
  返回总量与 `by_purpose`、`by_model`、`by_provider`、`by_ref`（含平均延迟）；
- `list_llm_usage_records`：最近明细。

## 3. 已接入记录的全部调用点

| 来源 (`purpose`) | 文件 |
| --- | --- |
| `story_stage:{theme/world/characters/outline/scene_cards/prose}` | `story_stage_llm_service.py` |
| `story_consistency`（含截断重试每次尝试） | `story_consistency_service.py` |
| `story_draft` | `story_generator_service.py` |
| `story_review` | `story_review_service.py` |
| `narrative_eval` | `narrative_eval_platform.py` |
| `narrative_rewrite` | `narrative_rewrite_platform.py` |
| `title_agent` | `title_agent_service.py` |
| `world_change_audit` | `world_change_audit.py` |
| `intent_classify` / `intent_cluster` | `intent_classifier_llm.py` / `intent_cluster_service.py` |
| `action_option` | `action_option_agent.py` |
| `ai_director` | `ai_director_agent.py` |
| `secret_thread` | `secret_thread_service.py` |
| `item_agent` | `item_agent_service.py` |
| `semantic_review` | `semantic_review_service.py` |
| `ai_player`（speaker/vote/intro/reply/simple_action/turn） | `ai_player_service.py` |
| `character_agent`（同步与流式统一在收尾处入账） | `character_agent_service.py` |
| `embedding_rag_usage` / `embedding_retrieval` | `rag_usage_service.py` / `retrieval_service.py` |
| `gm:{start/plan/narrate/ending/gm_assist/kp_ooc/story_prep/...}` | `infrastructure/llm/openai_compat.py`（同步、流式、JSON 重试） |

`grep -rln "chat/completions" app` 与 embedding 调用点已全部包含 `record_llm_usage`。

## 4. 查询入口与回归报告

- API：`GET /api/v1/quality-platform/llm-usage?ref_type=&ref_id=&purpose=&limit=`
  返回 `summary` 与 `records`。
- 回归运行结果新增：
  - 每个样本 `sample.llm_usage`（按该样本 metadata 过滤汇总）；
  - 运行级 `result.llm_usage`（总 token、成本、用途/模型/来源分桶）；
  - 失败运行同样附 `llm_usage`。
- `narrative_platform.evaluate_markdown` / `rewrite_evaluation` 绑定
  `narrative_artifact` / `narrative_evaluation` 来源（回归运行内保持外层 run 归属）。

## 5. 测试与治理

- 新增测试：
  - 用量归一化（输入/输出/推理 token、embedding total 回退）、上下文 metadata、
    API 汇总与明细；
  - `db_session` 内记录随事务提交、失败不破坏业务（保存点保护）；
  - 回归运行按样本/运行级汇总 `llm_usage`；
  - 一致性修订截断重试的两次调用（含截断失败尝试）均入账。
- 全量测试：**1083 passed, 5 warnings**；`scripts/layers.py check` PASS
  （11 层 / 173 模块）。

## 6. 真实运行验证记录

- 已在 v6 actives run 21（真实 `deepseek-flash`，人工中止前）验证账本落库：
  - `story_stage:theme` 10,864 tokens（含 reasoning 4,252）、`story_stage:world` 22,600 tokens
    （含 reasoning 10,863），均正确归属 `ref_type=narrative_regression_run/ref_id=21`
    与 `regression_case_id/regression_sample_index` metadata；
  - 由新分支 Agent 接入的 `branch_agent:plan` 用量同样走该账本（`ref_type=dynamic_branch` 或继承外层回归 ref）。
- 修复占位/分支/交互后的完整真实模型回归验收属于 P3，本轮按要求停在评测之前。
