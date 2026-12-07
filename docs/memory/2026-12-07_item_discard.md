# 2026-12-07 道具丢弃

## 结果

个人道具丢弃已落地，不可撤销。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`309 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 丢弃接口 | `POST /rooms/{id}/items/{item_id}/discard` |
| 服务 | `GameService.discard_item` |
| 事件 | `item.discarded` |
| 测试 | `tests/test_item_discard.py` |

## 规则

- 只允许丢弃个人道具；
- 只有获得者本人可以丢弃；
- 公共道具不能由玩家丢弃；
- 丢弃后 `status=discarded`，默认背包查询不再返回；
- 丢弃不可撤销；
- 已应用的效果不立即回滚，等房间结束按账本统一回滚。

## 验证

- 本人丢弃个人道具成功，`item.discarded` 写入；
- 公共道具丢弃被拒绝；
- 他人个人道具丢弃被拒绝。

## 下一步

前端个人/公共背包：

- 背包列表与描述；
- 双击使用、次数显示；
- 拖出丢弃确认；
- 公共道具只读。
