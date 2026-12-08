# 真实模型 RAG 贡献实测（2026-12-08）

## 跑法

```bash
python scripts/flywheel_baseline.py --scenario coc --repeats 1 --real \
  --out data/eval/flywheel_rag_smoke.json
```

配置：`deepseek-chat`，默认档，不接 v4；CoC 单局 6 回合。

## 结果

- 完成率 / 结局率 / 锚点：100% / 100% / 100%
- 必需事实召回：0.857（缺 1 条）
- 工具失败 / LLM 错误 / 降级 / 泄露：0 / 0 / 0 / 0
- 13 次 LLM 调用、55,732 tokens
- LLM 单次平均 2.17s，行动平均 4.78s

RAG 指标：

| 指标 | 值 |
| --- | --- |
| 命中 | 16 |
| 注入 | 0 |
| 去重 | 16 |
| 使用 | 0 |
| 来源 | `{'keyword': 12, 'single_char': 4}` |
| 必需事实来源 | `{'messages': 0, 'node': 2, 'retrieval': 0}` |

## 结论

**不是“检索没命中”，也不是“模型不用”，而是命中的 16 条全部被最近消息去重。**

- 6 回合对局的消息总量仍在 `CONTEXT_RECENT_MESSAGES=12` 窗口内；
- 检索命中的事件同时也是最近消息，去重后注入为 0；
- 因此 `rag_used=0` 是正确结果：没有任何检索内容进入 prompt。

必需事实主要来自节点提示（`node=2`），不是检索：

- 这是设计使然：`required_facts` 属于当前节点，节点 guidance 本来就会注入；
- 缺的 1 条是下一节点（钟腹刻字）的事实，玩家尚未到达时召回为 0，
  属于评测口径问题，不是检索失败。

## 该怎么看

- 短局（≤7 回合）：RAG 基本是安全网，贡献为 0 是正常；
- 长局（15+ 回合）或指代查询：最近窗口装不下，检索才会注入；
- 要看 RAG 价值，必须让 `rag_injected > 0`，否则谈不上“用没用”。

## 下一步 A/B

1. 长局场景（15+ 回合）跑 3 局，观察 `rag_injected / rag_used`；
2. 对比 `CONTEXT_RECENT_MESSAGES=12` vs `8`：
   - token 是否下降；
   - 连续性是否变差；
   - `rag_injected` 是否上升；
3. 若长局仍注入 0，再调 BM25 权重或引入向量；
4. 必需事实召回不靠 RAG，继续用节点 guidance 与线索证据。

## 口径

- 新增 `rag_injected_count` / `rag_deduped_count`，报表显示
  “命中 / 注入 / 使用”三段；
- `rag_sources` 统计去重前的来源，`rag_used_sources` 只统计真正进入叙事的来源。
