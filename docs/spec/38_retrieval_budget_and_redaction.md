# 检索预算、分源与生成前脱敏

> 版本：v0.3.22  
> 更新：2026-12-08  
> 状态：已实现  
> 关联：`16_context_memory_retrieval.md`、`21_state_effects_ledger.md`

## 1. 结论

P1 第一批只动 GM 的上下文与检索层，不接新模型、不引入向量依赖：

1. **动态 top_k**：短查询少召回、长查询多召回；
2. **分源标记与最近对话配额**：BM25 命中不被 recent 挤掉；
3. **生成前秘密脱敏**：角色暗线原文不进入本回合 prompt，
   消息与检索证据使用同一份“……”文本，去重仍然有效；
4. **可观测字段**：top_k、来源分布、脱敏条数写入 `context_meta`。

## 2. 动态 top_k

基础值 `RETRIEVAL_TOP_K=4`，按查询 bigram 数量调整：

| 查询词量 | top_k |
| --- | --- |
| ≤2 | 3 |
| 3–5 | 4 |
| ≥6 | 5 |

- 指代查询（“刚才/之前”）不额外扩张，避免 recent 占满；
- 显式传入 `RetrievalService(top_k=N)` 时固定为 N；
- `RETRIEVAL_DYNAMIC_TOP_K=false` 可退回固定值。

结果新增 `top_k` 字段，`context_meta.retrieval_top_k` 同步。

## 3. 分源与配额

每个检索项新增 `source`：

| source | 含义 |
| --- | --- |
| `keyword` | bigram/短语精确命中 |
| `bm25` | 仅 BM25 词频/文档频率得分 |
| `single_char` | bigram 零命中后的单字兜底 |
| `recent` | 指代查询补入的最近对话 |

- 结果新增 `sources` 计数，写入 `context_meta.retrieval_sources`；
- `RETRIEVAL_RECENT_QUOTA=2`：指代查询最多补 2 条 recent，
  剩余名额留给 BM25 命中；
- `single_char` 仍受 top_k 限制，不额外扩张。

### 3.1 摘要、亮点与世界书配额

| 来源 | 配置 | 口径 |
| --- | --- | --- |
| 长期摘要 | `MEMORY_SUMMARY_CONTEXT_BUDGET=600` | 按 JSON 字符预算保留最近条目 |
| 记忆亮点 | `MEMORY_HIGHLIGHT_CONTEXT_BUDGET=400` | 同上 |
| 世界书线索 | `WORLD_CLUE_CONTEXT_LIMIT=8` | 已发现线索过多时保留最近 8 条 |

- 预算内至少保留最新一条；
- `context_meta` 新增 `summary_chars / summary_trimmed /
  highlight_chars / highlight_trimmed / world_clues_trimmed`；
- 不裁剪节点图、NPC 信任层等结构性数据，避免改变规则行为。

### 3.2 检索贡献指标

两件事分开看：

1. **来源命中**：`rag_sources` 记录本回合各来源的命中条数
   （即使随后被最近消息去重也算命中）；
2. **真正注入**：`rag_injected_count` 是去重后进入 prompt 的条数；
   `rag_deduped_count` 是被最近消息覆盖的条数；
3. **真正使用**：`rag_used_count` / `rag_used_seqs` / `rag_used_sources`
   用“去掉玩家行动已有 bigram 后，与最终叙事共享至少 2 个 bigram”
   做粗略归因。

三者一起看才能区分：

- 命中高、注入 0：检索内容都在最近消息窗口里，RAG 只是重复；
- 注入高、使用 0：内容进了 prompt 但模型没采用；
- 注入高、使用高：检索真正贡献了叙事。

必需事实也做分源归因：

- `required_facts[i].sources`：`messages / retrieval / node`；
- `context_meta.required_fact_sources`：各来源贡献的事实条数；
- `turn_snapshot.required_fact_sources` 与飞轮汇总同步归档，
  可按局查看“事实到底由哪一路提供”。

飞轮报表新增：

```text
| RAG 命中 / 注入 / 使用 | 24 / 6 / 3（13%） |
| RAG 来源 | {'keyword': 20, 'recent': 4} |
```

### 3.3 查询精度过滤

长查询（>2 个 bigram）至少命中两个词项才进入候选，避免“最后/不是”
这类公共 bigram 把无关旧事件带进上下文：

- 单/双词短查询允许一个精确 bigram；
- 短语精确命中仍然放行；
- 只有弱命中被过滤时，不再触发单字兜底，避免噪声回流；
- 大查询零命中时，单字兜底保持原行为。

### 3.4 向量接口

- `VectorRetriever` Protocol 已定义，候选必须带事件 `seq`；
- `RETRIEVAL_VECTOR_ENABLED=false` 默认关闭；
- 启用后按 `RETRIEVAL_VECTOR_QUOTA` 单独限额，不挤占 BM25；
- 当前没有默认实现，保持零外部 embedding 依赖。

## 4. 生成前脱敏

在组装 prompt 前：

1. 收集本房间所有角色 `secret_line`（长度 ≥4）；
2. 对最近消息做脱敏；
3. 对检索证据做脱敏；
4. 再做“检索 vs 最近消息”去重（两边都是“……”文本，重复仍能识别）。

生成后的 `NarrationGuard` 保留，形成两道护栏：

```text
上下文组装 → 生成前脱敏 → LLM 生成 → 生成后 Guard → 落库
```

可观测字段：

- `context_meta.private_terms_count`
- `context_meta.messages_redacted`
- `context_meta.retrieval_redacted`

## 5. 验证

- 单测：
  - 短/长查询 top_k 分别为 3/5；
  - 显式 top_k 覆盖动态值；
  - 指代查询 `source=recent`；
  - 消息与检索证据都替换暗线原文；
  - 脱敏后仍能去重；
  - 摘要预算保留最新条目；
  - 必需事实分源归因；
  - RAG 使用判定要求至少 2 个新 bigram；
  - 向量接口默认关闭、启用后受配额限制。
- Mock 飞轮：2 局完成率 100%、锚点 100%、事实召回 0.857、
  `regression=false`；RAG 来源显示 `{'keyword': 24}`。
- 全量测试：`448 passed`。
- flash A/B（12/8/6 窗口）：三档完成率 100%，注入/使用随窗口缩小上升；
  详见 `docs/memory/2026-12-08_rag_contribution_finding.md`。

## 6. 取舍与缺口

- 脱敏按精确字符串匹配；模型改写的秘密不会被命中，
  仍依赖生成后 Guard；
- 角色主动公开暗线时也会被脱敏，可能损失少量上下文；
- 向量接口只有 Protocol，没有默认实现；
- 世界书配额目前只裁剪“已发现线索”，不裁剪节点/NPC 结构；
- `rag_used` 是 bigram 启发式，长叙事可能误判，仅作趋势指标。
