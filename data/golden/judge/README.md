# LLM Judge 人类校准

目标：验证 LLM 配对裁判的判断与人类评审是否对齐；**只校准相对排序**，
不要求绝对分。

## 1. 准备 pairs.json

至少 20–30 对故事；每对是同一场景/同一任务下的两个版本，例如：

- 修复前 vs 修复后；
- 旧提示词 vs 新提示词；
- 模型 A vs 模型 B；
- 真实模型 vs 基线。

```json
{
  "pairs": [
    {
      "id": "pair_01",
      "context": "黑鸦堡的雨夜，45 分钟 CoC 调查",
      "a": "data/golden/stories/version_a.json",
      "b": "data/golden/stories/version_b.json"
    }
  ]
}
```

`a` / `b` 可以是故事黄金集 JSON，也可以是纯文本。

格式示例见 `pairs.example.json`；示例里的 a/b 是同一份故事，只用于演示结构，
真正校准前必须替换成两个不同版本。

## 2. 导出盲评包

```bash
python scripts/judge_calibration.py \
  --export data/golden/judge/pairs.json \
  --out data/golden/judge/session-20261210 \
  --seed 7
```

生成：

- `blind_pairs.json`：随机 A/B 顺序，给评审/裁判看；
- `mapping.json`：真实 A/B 来源，评分结束后再看；
- `ratings.csv`：评审填写模板。

## 3. 人类评审

建议 2 名评审，各自独立填写 `ratings.csv`：

```csv
pair_id,rater,winner,coherence,consistency,...
pair_01,rater1,A,,,...
pair_01,rater2,B,,,...
```

- `winner` 只填 `A` / `B` / `tie`；
- 维度列可选，先填 overall 也能校准；
- 评审只看 `blind_pairs.json`，不要看 `mapping.json`。

## 3.1 网页盲评（可选）

如果不想直接看 JSON，可以生成一个离线小页面：

```bash
python scripts/judge_review_page.py \
  --session data/golden/judge/session-20261210 \
  --rater rater1
```

生成 `review.html` 后，用带统计 API 的小服务打开：

```bash
python scripts/judge_review_server.py \
  --session data/golden/judge/session-20261210 --port 8910
# http://127.0.0.1:8910/review.html
# http://127.0.0.1:8910/summary.html
```

页面：

- A/B 故事并排；
- 每边一个“好”按钮，点一个后另一个自动禁用；
- 点击后立即保存到 `ratings_store.json`；
- 每对一个建议栏，输入后自动保存；
- “查看统计”实时显示 A/B/tie 票数与建议；
- 统计页“导出全部评分 CSV”汇总所有评审；
- 盲评页也可以导出 `ratings_<rater>.csv` 作为单人备份。

统计页只显示 pair 和票数，不显示 `mapping.json` 的 A/B 来源。

## 4. 统计

```bash
# 人类彼此一致性
python scripts/judge_calibration.py --score data/golden/judge/session-20261210

# 再和 LLM Judge 对齐
python scripts/judge_calibration.py --score data/golden/judge/session-20261210 --with-llm
```

输出：

- `human_agreement`：评审两两一致率；
- `llm_agreement`：LLM 与人类多数意见一致率；
- 逐 pair 的 human/LLM 对照。

网页直接保存的 `ratings_store.json` 与导出的 `ratings_<rater>.csv` 都会被
`--score` 自动读取；不需要手动合并。

## 5. 判定建议

- 人类彼此一致率 < 0.6：先修 rubric 或样本，不要急着评 Judge；
- LLM vs 人类 ≥ 0.7：可把 Judge 用于版本相对排序；
- 存在系统性偏向（例如总是选更长/更靠前）：继续双向调用或调整提示；
- Judge 不用于发布硬门槛，硬门槛仍用 `story_eval` 的确定性 gates。

## 6. 1–5 分盲评分（补充）

`judge_calibration.py --export` 现在会同时生成：

- `ratings_1to5.csv`：每对故事 A/B 两行，填写 `overall` 与九个维度的 1–5 分（整体质量及各叙事维度）；
- `rubric-1to5.md`：1–5 分锚点与评分注意事项。

评审规则：
- 只依据 `blind_pairs.json` / `review.html` 中的玩家可见文本打分，不看 `mapping.json`；
- `ratings.csv` 填相对胜者（A/B/tie），`ratings_1to5.csv` 填 A/B 各自 1–5 分；
- `judge_calibration.py --score <session>` 会在 `score_summary` 汇总已填写的 A/B 均分与样本数；样本不足时只报告原始均分，不宣称统计显著或 Judge 已校准。
