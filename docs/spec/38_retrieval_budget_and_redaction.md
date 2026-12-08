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
  - 脱敏后仍能去重。
- Mock 飞轮：2 局完成率 100%、锚点 100%、事实召回 0.857、
  `regression=false`。
- 全量测试：`442 passed`。

## 6. 取舍与缺口

- 脱敏按精确字符串匹配；模型改写的秘密不会被命中，
  仍依赖生成后 Guard；
- 角色主动公开暗线时也会被脱敏，可能损失少量上下文；
- 向量检索仍不默认接入，先保证零外部依赖；
- 分源目前只有 BM25/关键词/最近对话，没有摘要/世界书分源。
