# 2026-12-07 道具结算与效果回滚

## 结果

房间结束/取消时，局内道具结算已落地。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`305 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 结算服务 | `app/application/item_settlement_service.py` |
| 触发点 | `GameService._set_status`：`ended` / `cancelled` |
| 效果回滚 | 读取 `effect.applied(source_type=item_use)`，按 before/after 反向应用 |
| 道具清理 | active 道具置为 `expired` |
| 事件 | `effect.rolled_back`、`item.expired`、`adventure.rollback_triggered` |
| 测试 | `tests/test_item_settlement.py` |

## 规则

- 只回滚本房间 `item_use` 来源的效果；
- 已回滚过的原始事件不重复回滚；
- 回滚按实际 before/after 计算，clamp 后也能回到原值；
- 道具不物理删除，保留审计记录并置为 `expired`；
- 效果回滚失败计入 `failed`，不阻塞房间结束；
- 没有 active 道具且没有回滚时，不写 `adventure.rollback_triggered`。

## 验证

测试覆盖：

- 个人道具使用后 SAN 提升；
- 房间结束后 SAN 回到使用前；
- 个人/公共道具均 `expired`；
- `effect.rolled_back`、`item.expired`、`adventure.rollback_triggered` 写入。

## 未做

- 丢弃确认与 `item.discarded`；
- 硬核死亡清空背包的特例；
- 节点伴生关键道具发放；
- 前端背包 UI；
- 多角色/多人房间的逐角色回滚展示。

## 下一步

1. 节点伴生 `key_item` 发放；
2. 丢弃确认与 `item.discarded`；
3. 前端个人/公共背包与双击使用。
