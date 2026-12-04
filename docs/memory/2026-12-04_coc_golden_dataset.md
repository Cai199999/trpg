# 真实 CoC 完整对话黄金数据集

> 日期：2026-12-04  
> 用途：故事 Agent 的节奏/结构参照与评测基线  
> 版权：字幕来自公开视频，版权归原作者；仅本地研究使用，不随仓库分发。

## 1. 数据来源

| 片目 | BV | 时长 | 角色 |
| --- | --- | --- | --- |
| 冷杉下的低语 01 | `BV11AUdYFECD` | 29:12 | 短局：委托 → 小镇调查 → 疗养院 |
| 低电 上篇 | `BV1V24y177sX` | 2:47:57 | 长局：警局简报 → 多地点调查 |

完整片目列表与结构摘要见 `2026-12-04_coc_actual_play.md`。

## 2. 本地目录

```text
data/golden/coc/
  raw/                原始 SRT（gitignored）
  normalized/         逐段对话 JSONL（gitignored，含全文）
  stats/              结构统计（可提交，不含全文）
  manifest.json       来源、统计摘要、版权说明
```

`raw/` 与 `normalized/` 已在 `.gitignore` 中排除；仓库只提交脚本、manifest 与结构统计。

## 3. 数据格式

`normalized/<bvid>.jsonl` 每行：

```json
{
  "source": "BV11AUdYFECD",
  "index": 12,
  "start_s": 123.4,
  "end_s": 131.2,
  "kind": "check|player|gm|npc|question|other",
  "text": "该段完整字幕文本"
}
```

`stats/<bvid>.json`：

- `duration_min`、`segments`、`chars`
- `kind_counts` / `kind_ratio`
- `checks`、`checks_per_10min`
- `question_rate`、`hook_rate`
- `avg_segment_chars`

## 4. 重建

```bash
python scripts/build_coc_golden.py --raw-dir data/golden/coc/raw
```

脚本只做规则启发式分类，不调用模型。

## 5. 当前统计

| 指标 | 冷杉下的低语 | 低电 上篇 |
| --- | --- | --- |
| 时长 | 29.2 min | 167.9 min |
| 分段 | 106 | 109 |
| 检定段 | 9 | 1（字幕未覆盖全部掷骰） |
| 检定/10 分钟 | 3.08 | 0.06 |
| 玩家行动占比 | 14.2% | 6.4% |
| GM 叙事占比 | 7.5% | 0.9% |
| 悬念钩子占比 | 9.4% | 1.8% |

> 分类是字幕启发式，不等于真实发言角色；长局字幕对掷骰/说话人覆盖不完整，
> 因此统计只用于“量级参考”，不用于精确断言。

## 6. 怎么用于故事 Agent 评测

对 AI GM 生成的一局，计算同一组指标并与真实数据对比：

- **检定频率**：短局参考 2–4 次/10 分钟；长局字幕覆盖不足，不作为硬指标。
- **玩家/GM 比例**：真实短局玩家行动约占 14%，GM 长叙事占多数；AI 不应每回合都长篇独白。
- **悬念钩子**：真实短局约 9% 的段落在场景结尾制造新发现/危险。
- **NPC 互动**：真实跑团 NPC 有目的和态度；AI 每 2–3 个场景至少一次 NPC 交涉。
- **失败前进**：真实跑团失败检定继续推进，但会付出资源/线索/时间代价。

建议增加一个 `style` 评测维度：把 AI 一局的检查频率、玩家/GM 比、钩子率、
平均叙事长度与上述参考区间并列展示，而不是只看看完局率。

## 7. 限制

- 字幕逐句切分，缺少说话人 diarization，`kind` 只是启发式。
- 标点缺失导致 `question_rate` 偏低。
- 版权限制：全文只本地使用，不进入 Git、不对外分发。
