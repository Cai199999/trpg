# 2026-12-07 玩家明确拒绝与保底收束

## 结果

玩家明确拒绝继续时有了独立流程，不再只当作普通偏离。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`353 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 拒绝识别 | `immersion_guard.is_explicit_refusal` |
| 拒绝文本 | `refusal_text` |
| 流程 | `GameService._handle_explicit_refusal` |
| 事件 | `player.refused`、`ending.guaranteed_entered` |
| 快照 | `entry_kind=player_refusal`、`intent=refusal` |
| 测试 | `tests/test_player_refusal.py` |

## 行为

第一次拒绝：

- 不调模型、不调工具；
- 尝试局部替代路线：`choose_recovery_link` + `materialize_recovery_node`；
- 物化 recovery 节点后，当前节点切到该节点，保留原目标；
- 叙事：“你停下脚步，转身离开原来的路……”；
- 写 `player.refused(count=1)`、`recovery.node.created(reason=player_refused)`；
- 如果无法物化（无可用 link / 关闭 recovery / 已在 recovery），则留在原地。

连续第二次拒绝（仅房主/GM）：

- 不再物化新的替代路线；
- 选 guaranteed 结局（没有则回退 `select_ending`）；
- 写 `ending.guaranteed_entered(reason=player_refused)`；
- 调 `ItemSettlementService` 回滚道具效果并清理；
- 房间结束，快照 `ended=true`。

非房主玩家拒绝：

- 永远不能结束房间；
- 只尝试替代路线，无法物化时留在原地；
- `player.refused.can_end=false`；
- 结束游戏仍只能由房主通过结束房间接口触发。

## 拒绝短语

- 我不玩了 / 不想玩了
- 不想继续 / 不继续了
- 退出游戏 / 结束这局 / 结束吧
- 我拒绝 / 放弃继续

## 验证

- 第一次拒绝：房间未结束、节点不变；
- 第二次拒绝：进入 guaranteed 结局、事件与快照正确；
- 全量 353 项测试通过。

## 未做

- 玩家拒绝后的替代路线重规划细分；
- 拒绝原因分类与飞轮校准；
- 多人房间的“部分玩家拒绝”流程。
