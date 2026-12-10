# 真实对局故事黄金集

这里保存**真实模型跑完整局后的完整事件流**，用于故事 Agent 的逐回合对照，
不是 Mock 基线，也不是自动重放脚本。

## 为什么需要它

只判断“接口 200、节点推进、结局出现”会漏掉真正的问题：

- GM 叙事有没有兑现检定结果；
- 检定失败是否只是换了一段话；
- 分支是否跳过了重要场景或道具；
- AI 同伴是否抢话、重复话；
- 结局是否来得太晚或太突然。

因此黄金集保留完整事件流，并派生每回合的玩家行动、GM 叙事、检定、AI 发言、
节点变化、道具和结局。评审时必须**读对方实际回了什么**，不能只看状态字段。

## 文件格式

`schema_version: story_golden.v1`

- `source`：房间、模组、规则、开始/结束时间；
- `observed`：行动数、检定数、AI 发言分布、节点路径、道具、结局、质量标记；
- `expectations`：回归目标（不是历史表现）；
- `turns`：按 `action.declared` 分组的回合视图；
- `events`：完整事件流，含 DM/暗骰事件；
- `review`：人工阅读后的故事评价与已知偏差。

## 当前样本

| 文件 | 模组 | 行动数 | 结局 | 备注 |
| --- | --- | ---: | --- | --- |
| `the_sleepless_castle_room104.json` | 黑鸦堡的雨夜 | 16 | `ending_cost` | 真实模型试玩；含修复前的双骰、AI 抢话历史偏差 |
| `the_sleepless_castle_room3.json` | 黑鸦堡的雨夜 | 16 | `ending_lost` | **2026-12-10 用户盲评偏好**；修复后版本，作为后续演进参照 |
| `the_sleepless_castle_room5.json` | 黑鸦堡的雨夜 | 22 | `ending_cost` | 候选：短叙事 + 行动选项 + 名词高亮；待与 room3 盲评 |

## 故事设定基线

- `the_sleepless_castle_story_bible.md`：v2 故事基线草案，记录人物知识、调查链、红鲱鱼与结局含义。
- 该文档是设定参考，不是对局导出；历史 `room*.json` 事件流不改写。

## 新增样本

```bash
python scripts/export_story_golden.py \
  --room-id <room_id> \
  --database-url sqlite:///./data/trpg_coc.db \
  --out data/golden/stories/<name>.json \
  --note "模型、场景、验收目的"
```

导出后补充 `review`：

- 逐回合读 GM 叙事，记录“检定结果是否被叙事兑现”；
- 记录分支跳关、道具缺失、AI 抢话、结局过早/过晚；
- 不要修改 `events`；历史偏差通过 `quality_flags` 和 `review` 记录。

## 使用边界

- 黄金集不自动调用模型，不替代 Mock 回归；
- 真实模型重跑同一局会因随机性不同，不能逐字 diff；
- 对照的是结构、节奏、兑现关系和边界，不是文案完全相同。
