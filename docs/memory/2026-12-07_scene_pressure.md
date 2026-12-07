# 2026-12-07 scene_pressure 节奏控制

## 结果

叙事长度与决策密度接入场景压力。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`338 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 压力推导 | `app/domain/narration_pacing.py:scene_pressure_for` |
| 上下文 | `ContextService.build` 输出 `scene_pressure` |
| 提示 | `openai_compat` system prompt 增加“场景压力”段 |
| 硬截断 | `cap_narration`，只在句子边界截断 |
| 快照 | `TurnSnapshot.scene_pressure`、`final_narrative_chars` |
| 配置 | `NARRATION_PRESSURE_CAP_ENABLED`、高/常规/低 max chars |
| 测试 | `tests/test_scene_pressure.py` |

## 推导规则

- 场景显式 `pressure` 优先；
- 节点显式 `pressure` 次之；
- `combat` → high；
- `recovery` → low；
- 无出口关键节点（终局对峙）→ high；
- 其他 → normal。

## 长度档位

| 压力 | 提示长度 | 硬截断上限 |
| --- | --- | --- |
| high | 100–200 字 | 260 |
| normal | 300–600 字 | 700 |
| low | 800–1200 字 | 1300 |

硬截断优先切在 `。！？；` 或换行；找不到合适边界时在 cap 处补“……”；
可通过 `NARRATION_PRESSURE_CAP_ENABLED=false` 关闭。

## 验证

- combat/recovery/终局/普通节点推导正确；
- prompt 包含对应长度档位；
- 长叙事按句子边界截断；
- 快照记录 `scene_pressure` 与 `final_narrative_chars`；
- 全量 338 项测试通过。

## 未做

- 幻象选择结构化；
- NPC 主动介入与世界后果的独立策略路由；
- 用飞轮校准各档位实际长度。
