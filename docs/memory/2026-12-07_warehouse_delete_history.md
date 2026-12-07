# 2026-12-07 仓库删除与操作历史

## 结果

账号资产操作补齐删除与审计。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`326 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 审计表 | `warehouse_event` |
| 迁移 | `0019_warehouse_events` |
| 历史 API | `GET /me/warehouse/history?limit=` |
| 删除仓库道具 | `DELETE /me/warehouse/{id}` |
| 删除背包道具 | `DELETE /me/backpack/{id}` |
| 前端 | 仓库/背包卡片删除按钮 + 最近操作列表 |
| 测试 | `tests/test_account_backpack.py` |

## 审计动作

- `move_to_backpack`
- `move_to_warehouse`
- `withdraw`
- `deposit`
- `return`
- `delete`

事件记录：`item_id`、`from_container`、`to_container`、`room_id`、`profile_id`、名称与时间。

## 规则

- 删除为软删除 `status=deleted`，保留审计；
- 只能删除当前账号、对应容器的 active 道具；
- 删除不可撤销；
- 历史按时间倒序，默认 50，最多 200。

## 前端

- 仓库卡片：移入背包 / 带入房间 / 删除；
- 账号背包卡片：移入仓库 / 带入房间 / 删除；
- 最近操作显示“动作「名称」时间”。

## 验证

- 移入背包产生历史事件；
- 删除后列表不再返回，历史保留 delete；
- 全量 326 项测试通过。

## 未做

- 历史分页/筛选；
- 个人背包搜索/排序；
- 容量按规则集覆盖。
