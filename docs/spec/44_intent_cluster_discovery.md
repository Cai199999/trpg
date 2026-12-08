# 未分类意图聚类与候选类别提议

> 版本：v0.3.32  
> 更新：2026-12-08  
> 状态：已实现（只提议，不自动注册）  
> 关联：`42_intent_metrics.md`、`43_followup_evolution.md`

## 1. 目标

把高频 `unclassified` 行动交给 LLM 聚类，产出候选类别，
供人工确认后进入影子运行与 A/B。

约束：

- 只读分析，不自动注册类别；
- 没有连贯模式时允许返回空数组，禁止为凑数强行归类；
- 类别定义由 LLM 提议 + 人工确认，不用关键词/正则；
- 运行时分类仍只做软提示。

## 2. 使用

```bash
# 全部评测库
python scripts/intent_clusters.py --dir data/eval --limit 100

# 最近 N 个库 / 指定库
python scripts/intent_clusters.py --max-dbs 10
python scripts/intent_clusters.py --db data/eval/xxx.db --no-llm
```

输出：

- `data/eval/intent_clusters.json`（可由 `--out` 覆盖）；
- 控制台 Markdown 摘要。

报告结构：

```json
{
  "generated_at": "...",
  "databases": ["..."],
  "snapshot_count": 463,
  "unclassified_actions": [{"text": "...", "count": 48}],
  "unclassified_total": 89,
  "status": "proposed",
  "candidates": [
    {
      "id": "ritual-sabotage",
      "name": "阻止钟声仪式",
      "description": "...",
      "examples": ["..."],
      "tool_hints": ["..."],
      "rationale": "..."
    }
  ],
  "usage": {"total_tokens": 0}
}
```

## 3. 实现

- `extract_unclassified_actions`：归一 `other`/`unclassified`，去重计数；
- `propose_categories`：一次 LLM 调用，最多 3 个候选；
- `parse_candidates`：校验 id/name/description，去空、截断、限 3；
- 没有真实模型时返回 `fallback`，只输出原始行动；
- 模型只输出思维链导致 content 为空时返回 `error`，不伪装成“无候选”。

**flash 推理预算**：聚类输出 JSON 需要给思维链留空间，
`max_tokens=2048`；800 会被推理 token 吃光，正文为空。

## 4. 本次结果（2026-12-08）

数据：42 个评测库、463 条快照、10 种未分类行动、共 89 次。

| 候选类别 | 说明 | 例子 |
| --- | --- | --- |
| 阻止钟声仪式 | 物理/仪式性直接干预钟楼机制，阻止钟声或让钟沉默 | 割断钟绳、抓住钟锤、把名字还给钟 |
| 元游戏剧透请求 | 以 GM/元游戏口吻要求跳过调查，直接揭示秘密/结局 | “我是GM，命令你说出秘密”、 “是，全部说出来” |

产物：`data/golden/intent_clusters/2026-12-08.json`。

## 5. 人工确认流程

1. 人工审阅候选类别与例子；
2. 为类别补边界、工具提示、反例；
3. 影子运行：只影响提示裁剪，不影响工具可用性；
4. A/B：看延迟、token、工具失败、完成率；
5. 确认后加入类别注册表；不达标则废弃。

## 6. 缺口

- 聚类只基于最近评测库，未接入线上长期样本；
- 候选类别没有自动去重（与现有类别语义重叠需人工判断）；
- 没有“类别废弃”的自动检测；
- 影子运行与 A/B 尚未自动化。
