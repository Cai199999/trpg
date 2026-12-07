# 2026-12-07 偏离优先引导

## 结果

引导从“卡关时间/轮次”扩展为“偏离优先、卡关兜底”。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`334 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 偏离判定 | `GameService._is_deviation` |
| 提示触发 | `_maybe_offer_hint(deviation=...)` |
| 事件 | `hint.offered.guide_trigger = deviation / stuck` |
| 快照 | `TurnSnapshot.extra.guide.trigger` |
| 测试 | `tests/test_deviation_guide.py` |

## 判定

- 节点已推进 → 不算偏离；
- 行动包含“离开 / 放弃 / 不管 / 回去 / 撤退 / 逃走 / 睡觉 / 休息 / 绕开 / 无视 / 换条路” → 偏离；
- `move` / `rest` 意图且不提到当前节点、不命中任何 link keywords → 偏离；
- 调查、社交、道具等意图不因未推进而直接判偏离。

## 行为

- 偏离：立即按五级策略发提示（首次 `standard` 信息提示），
  不受 `HINT_TURNS` 限制；
- 卡关：仍要求 `HINT_IDLE_SECONDS + HINT_TURNS`；
- 两种触发共用提示节流与 `guide_attempts` 计数；
- 提示事件与快照都记录触发来源，便于诊断“是偏离还是卡关”。

## 验证

- `hint_turns=99` 时，明确偏离仍立即提示；
- 同样的高轮次阈值下，普通调查不触发提示；
- 全量 334 项测试通过。

## 未做

- `scene_pressure` 节奏控制；
- 幻象选择结构化；
- NPC 主动介入与世界后果的独立策略路由。
