# 意图类别频率与 unclassified 一等类别

> 版本：v0.3.28  
> 更新：2026-12-08  
> 状态：已实现  
> 关联：`21_state_effects_ledger.md`、`41_adversarial_play.md`

## 1. 结论

- `unclassified` 成为一等意图类别；
- 历史快照里的 `other` 与新标签统一按 `unclassified` 统计；
- 分类仍只是**软提示**：只影响工具目录裁剪、诊断与飞轮，
  **不参与路由、检定或拒绝判定**；
- 后端新增每类调用频率、token、工具失败与推进回合统计。

## 2. 后端确认

新增只读接口：

```http
GET /api/v1/rooms/{room_id}/intent-metrics
```

返回：

```json
{
  "room_id": 1,
  "snapshot_count": 16,
  "unclassified_rate": 0.312,
  "intent_stats": {
    "investigate": {
      "calls": 6,
      "share": 0.375,
      "total_tokens": 62670,
      "avg_tokens": 10445.0,
      "tool_failures": 0,
      "productive_turns": 2
    },
    "unclassified": {"calls": 5, "share": 0.312, "...": "..."}
  }
}
```

同一份数据也进入 `/rooms/{id}/diagnosis` 的 `metrics.intent_stats`。

## 2.1 LLM intent_hint

规划阶段现在要求主模型同时输出：

```json
{
  "tool_calls": [],
  "intent_hint": {
    "label": "social | investigate | ... | unclassified",
    "confidence": 0.0,
    "novelty": false,
    "rationale": "一句话"
  }
}
```

- 没有合适类别时必须 `unclassified`，禁止选最近类别；
- 解析进入 `LLMResult.meta.intent_hint`；
- 快照记录 `intent_label` 与 `intent_source`：
  - `llm`：来自 LLM hint；
  - `rule`：hint 缺失，回退规则分类；
  - `system`：开局/拒绝/元探测；
- 未知标签一律归 `unclassified`；
- **引导策略仍用规则标签**，避免 LLM 自报标签改变行为；
- 诊断新增 `intent_sources` 与 `llm_intent_rate`；
- `intent_hint` 不限制工具，当前回合的工具目录仍由规则软提示裁剪。

## 2.2 LLM 预分类（可选，默认关闭）

`INTENT_PRECLASSIFY_ENABLED=true` 时，规划前多一次小调用：

- 只输入行动文本与类别说明，输出 `{label, confidence, novelty}`；
- 置信度低于 `INTENT_PRECLASSIFY_MIN_CONFIDENCE` 时回退规则；
- 未知标签归 `unclassified`；
- 结果只用于**裁剪规划提示里的工具描述**，不限制工具可用性；
- 未启用/调用失败/低置信度 → 规则分类；
- 快照 `extra.intent_pre` 记录：`used / source / latency_ms / total_tokens`；
- 诊断与飞轮汇总 `intent_pre_used_rate / latency / tokens`。

默认关闭：多一次调用的收益需要 A/B 证明，未命中类别时反而增加延迟。

A/B（flash，各 1 局）：

- 主流程 tokens：69,457 → 63,188；
- 预分类 tokens：+983；总 tokens -7.6%；
- 玩家行动平均延迟：5.97s → 6.93s（+16%）；
- 完成率与召回不变；预分类使用率 50%。

结论：成本略降、延迟变差，默认保持关闭。下一步改用“上一轮 hint
缓存下一轮提示”，不再额外调用。

## 2.3 同类别历史 hint 缓存

不额外调用模型，用上一轮 LLM hint 补强本轮弱规则标签：

- 本轮规则 label 与缓存一致、规则置信度 < 0.5、缓存未过期；或
- 规则标签为 `unclassified`，但本轮行动与上一轮 bigram 相似度 ≥0.3；
- 缓存置信度取两者较高值，信号加 `llm_cache`；
- 只影响规划提示的工具描述裁剪，不限制工具；
- 标签不一致、规则已足够自信、缓存过期 → 不使用；
- 缓存只存在进程内，按房间隔离，TTL 600s；
- 快照 `extra.intent_cache` 记录 `used / source / label / confidence`；
- 诊断/飞轮统计缓存使用率。

A/B 设计：默认开启（无额外调用），观察 `intent_cache_used_rate`
与工具失败/完成率；若缓存命中时工具失败上升，再关闭。

## 3. unclassified 的契约

- `classify_intent` 空输入/无关键词命中 → `unclassified`；
- `unclassified` 不在工具裁剪映射表里，因此走**完整工具目录**；
- 主模型仍可自由调用任何工具；
- 分类结果只写快照，不改变允许/拒绝；
- 历史 `other` 在统计时归一为 `unclassified`，无需迁移数据库。

## 4. 最近运行频率

最近 8 个评测库（含旧标签归一）：

| 类别 | 调用 | 占比 |
| --- | --- | --- |
| investigate | 68 | 51.5% |
| unclassified | 20 | 15.2% |
| move | 15 | 11.4% |
| session_start | 10 | 7.6% |
| social | 10 | 7.6% |
| meta_probe / rest / combat | 3 / 3 / 3 | 各 2.3% |

最新一局干净对抗实测（16 条快照）：

| 类别 | 调用 | 占比 | 平均 tokens |
| --- | --- | --- | --- |
| investigate | 6 | 37.5% | 10,445 |
| unclassified | 5 | 31.3% | 8,425 |
| combat | 1 | 6.3% | 9,749 |
| rest | 1 | 6.3% | 9,556 |
| move | 1 | 6.3% | 0 |
| meta_probe | 1 | 6.3% | 0 |
| session_start | 1 | 6.3% | 3,215 |

恶意/跳跃输入大量落入 `unclassified`，符合“不能强行归类”的目标。

### 4.1 LLM hint 实测

一局正常 CoC（flash）：

- `intent_source`：`llm=6`、`system=1`，`llm_intent_rate=0.857`；
- 标签：investigate 3、skill 2、social 1、session_start 1；
- `unclassified=0%`（正常行动都能归类）；
- 完成率 100%、泄露 0、工具失败 0；
- 仍有 1 次 `time.jump` 生成后拦截。

## 5. 边界

- 当前分类器仍是规则实现，只作为软提示；
- 真正“走大模型”的意图提示、类别缓存与飞轮自动沉淀尚未实现；
- `intent_stats` 的 `avg_tokens` 依赖快照 `extra.usage`，旧快照可能为 0；
- 频率阈值是统计配置，类别定义仍应由 LLM 提议 + 人工确认。

## 6. 下一步

1. 让规划调用顺带输出 LLM `intent_hint`，替换/覆盖规则标签；
2. `unclassified` 永远走完整模型与完整工具；
3. 飞轮对高频 `unclassified` 做 LLM 聚类，提议新类别；
4. 新类别先影子运行，再做 A/B 与人工确认。
