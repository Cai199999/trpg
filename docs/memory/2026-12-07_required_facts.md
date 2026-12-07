# 2026-12-07 必需事实与召回率

## 结果

P0.2 第一段落地：节点卡声明必需事实，缺失时主动注入并进入诊断。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`358 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| run sheet schema | `required_facts: string[]` |
| CoC 示例 | `kn_01/kn_02/kn_04` |
| 召回判断 | `ContextService`：最近消息 + retrieval 文本 |
| 缺失注入 | `context.required_facts` |
| 指标 | `context_meta.required_facts_count/recalled/missing/required_fact_recall` |
| 快照 | `required_fact_recall`、`missing_required_facts` |
| 诊断 | `rag.required_fact_miss` |
| 测试 | `tests/test_required_facts.py` |

## 口径

- 必需事实由节点卡显式声明，模型自报不算；
- 没有 required_facts 的节点召回率记为 1.0；
- 缺失事实仍注入上下文，不让模型“碰巧想起来”；
- 召回率只做观测与诊断，不阻塞叙事；
- 诊断仅在样本 ≥3 且均值 <0.8 时报警。

## 验证

- 上下文包含 required_facts 与召回指标；
- 行动快照记录 required_fact_recall；
- 内容包 schema 与示例存在；
- 低召回合成快照触发 `rag.required_fact_miss`；
- 全量 358 项测试通过。

## 未做

- 生成后断言抽取；
- 时间一致性检查；
- 状态矛盾检测；
- 语义一致性审核的可选接入。
