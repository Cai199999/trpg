# 14.8A RAG 结构化日志、脱敏回放与召回评测骨架（2026-12-30）

> 对应演进计划 14.8.1 工作项 A（先做、低风险观测先行）。
> 目标：每次检索可查询、可脱敏回放、可判断 hit/dedupe/inject/use 是否正确，
> 为后续 14.8B 分层语义记忆与 14.8C 召回调优提供可验证数据；不改变默认检索/生成行为。

## 1. 日志 Schema（`rag_log.v1`）

领域模块 `app/domain/rag_log.py` 定义并校验字段，表 `rag_retrieval_log`（迁移 `0041_rag_retrieval_logs`）：

- **关联维度**：`room_id / turn_id / node_id / chain_id / branch_id / trace_id / phase / scope / status`；
- **查询**：脱敏后原文 `query`、`query_normalized`、`query_hash`、指代词命中
  `reference.phrases / is_reference / terms`、确定性实体候选 `entities`；
- **过滤条件**：`filters.event_types / scope / visibility / exclude_seq / seq_before /
  time_range / viewer_profile_id / scene_id / node_id / chain_id / branch_id /
  gm_action_echo_filtered`；
- **候选事件**：`candidates[]` 仅含 `event_id / seq / type / category / score / source /
  rank / text_hash / redacted`，**不含事件原文**；
- **去重记录**：`dedupe.removed[]`（event_id/seq/type/text_hash/reason）与计数、
  `recent_messages`；
- **注入结果**：`injection.prompt_section / count / seqs / event_ids / text_hashes /
  chars / char_budget / top_k / fallback / sources`；
- **模型使用判定**：`usage.status(used/unused/pending) / used_seqs / lexical_used_seqs /
  semantic_used_seqs / unused_seqs / match_types / semantic_status / semantic_threshold /
  semantic_pending / semantic_error`；
- **观测安全**：`latency_ms`、`embedding.{enabled,used,tokens,fallback,model,error}`、
  `redaction.{private_terms_count,query_redacted_count,injected_redacted_count,
  candidate_redacted_count,total_count}`、`counts`（候选/去重/注入/使用/词面/语义）。

## 2. 写入、脱敏与使用回写

- `app/application/rag_log_service.py`：`record_rag_log` 在 savepoint 内写入，失败不阻断
  对局事务；`update_usage` 回写模型使用判定；`list_logs / get_log / summary / prune /
  replay_log / evaluate_eval_set`。
- `RetrievalService.retrieve`：补充候选元数据（事件 ID/分数/来源/排名/文本哈希）、
  过滤条件、指代词、耗时与向量 embedding 状态/错误/token（`last_usage_tokens`）；
  检索/排序/去重/注入逻辑保持不变。
- `ContextService.build`：
  - 新增可选 `turn_id / trace_id` 参数，由 `GameService.start/act/swipe` 传入；
  - `_redact_retrieval` 同步更新脱敏文本哈希与候选 redacted 标记；
  - `_dedupe_retrieval` 记录被最近消息去重的 `removed_items`（seq/event_id/reason）；
  - 脱敏+去重后写入检索日志，并把 `rag_log_id` 写入 `context_meta` 与 `retrieval.log_id`。
- 使用判定回写：
  - `DebugSnapshotService.record` 把 `rag_usage` 回写到快照引用的检索日志，并在快照
    payload 写入 `rag_log_id`；
  - `backfill_pending_rag_semantics` 补齐延迟语义判定时同步更新检索日志 usage；
  - `GameService.act` 额外用最终叙事对 **narrate** 检索日志做使用判定回写（plan/narrate
    日志均可在回放中定位 use 环节）；`recall` 玩家检索也记录 `scope=player` 日志。

## 3. API / 质量中台 / 脚本

- API：
  - `GET /api/v1/quality-platform/rag-logs`（room/turn/phase/scope/node/chain/status/
    window_days/limit/offset；返回 summary + items + retention_days）；
  - `GET /api/v1/quality-platform/rag-logs/{log_id}`（完整脱敏 payload）；
  - `POST /api/v1/quality-platform/rag-logs/{log_id}/replay`（可选 expected_seqs/top_k，
    纯回放、幂等）；
  - `GET /api/v1/quality-platform/summary` 新增 `rag_logs` 聚合。
- 质量中台页面（`app/static/quality_platform.html`）：新增「RAG 检索日志」趋势表
  （命中/注入/使用/去重/延迟/保留期）与单条回放按钮。
- 离线脚本 `scripts/rag_logs.py`：`--summary / --list / --replay-log / --replay-file /
  --evaluate / --prune [--older-than-days] / --json-out`。
- 标注检索评测集骨架：`data/golden/rag_eval/retrieval_eval_set.json`（`rag_eval_set.v1`，
  5 条骨架：回指/纯回指/线索/玩家秘密隔离/负样本；支持后续回填 expected_seqs/log_id）。
- 清理策略：保留期配置 `RAG_LOG_RETENTION_DAYS`（默认 30 天），`prune` 删除过期记录；
  `RAG_LOG_ENABLED`（默认开启）、`RAG_LOG_MAX_CANDIDATES`（默认 50）、
  `RAG_LOG_QUERY_MAX_CHARS`（默认 1000）。

## 4. 自动测试

新增 `tests/test_rag_log.py` 8 项：

1. 日志 schema 与脱敏：查询/注入文本/embedding 错误里的暗线秘密全部替换，payload 中
   不出现秘密原文与候选原文；候选只有 ID/元数据/哈希；
2. 去重记录：`_dedupe_retrieval` 记录 removed seq/reason，日志注入不含被去重项且回放一致；
3. 离线回放幂等与召回指标：同 payload 两次回放完全相等，Recall@K / Precision@K / MRR /
   注入召回 / 使用召回正确；注入不属于候选时 `consistent=false`；
4. 上下文集成：mock 对局产生 start/plan/narrate 日志，快照 `rag_log_id` 关联并回写 usage；
5. 秘密隔离集成：暗线原文不出现在任何日志（含 recall/action 查询与检索项）；
6. 统计/过滤/清理/API：房间/阶段/范围过滤、summary 聚合、过期 prune、质量中台
   list/detail/replay/summary 端点与回放幂等；
7. 检索层元数据：过滤条件/指代词/候选无原文/向量失败 error 字段记录；
8. 标注评测集：骨架 schema、未标注计数、标注后用合成日志计算 Recall@K/Precision/MRR。

门禁：

- 全量 MySQL 随机顺序 + 覆盖率门禁：**1165 passed / 行覆盖率 86.67%**；
- `scripts/layers.py check`：PASS（11 层 / 191 模块，新模块已登记 L8）；
- 既有 retrieval/context/debug_snapshot/p3 回归全部通过（默认检索行为不变）；
- `dev_up.py` 重启后 coc/dnd/custom/portal `/health` 均 200；
- CLI 离线回放/评测 smoke 通过。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/rag_log_acceptance.py`：60 分钟模组「退潮电台」真实房间，开始 + 3 次
  行动（含回指问题「你刚才说无线电里有什么声音？请再复述一下。」）+ 玩家 recall 查询；
- 产物 `data/golden/eval/rag_log_acceptance_20261230.json`：**passed=true**；
  - 8 条日志（phases=start/plan/narrate/recall），其中 5 条指代查询日志；
  - 7 条命中候选、2 条注入、1 条模型使用（narrate 日志 lexical 使用）；
  - 回放 hit/dedupe/inject/use 各环节完整、`consistent=true` 且两次回放相同；
  - summary 聚合 by_phase/by_day/各速率正确；
  - 暗线秘密未出现在任何日志；`llm.fallback=0`（真实模型完成 3 轮叙事）；
  - 观测前后默认检索行为对比：`recall` 与直接 `RetrievalService.retrieve(scope=player)`
    返回的事件 seq 完全一致（`[5,16,18,32]`），且 recall 返回已带 `log_id`。
