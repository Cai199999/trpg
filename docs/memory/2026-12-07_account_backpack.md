# 2026-12-07 账号背包与三层转移

## 结果

补齐“仓库 → 背包 → 房间”三层结构。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`325 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 容器字段 | `warehouse_item.container`（warehouse / backpack） |
| 迁移 | `0018_account_backpack` |
| 仓库搜索 | `GET /me/warehouse?q=` |
| 背包搜索 | `GET /me/backpack?q=` |
| 仓库 → 背包 | `POST /me/warehouse/{id}/to-backpack` |
| 背包 → 仓库 | `POST /me/backpack/{id}/to-warehouse` |
| 背包 → 房间 | `POST /me/warehouse/{id}/withdraw`（仓库/背包均可） |
| 房间 → 背包 | `POST /me/warehouse/deposit` |
| 前端 | 仓库抽屉增加账号背包搜索与移入/移出按钮 |
| 测试 | `tests/test_account_backpack.py` |

## 容量

- 仓库：`ITEM_WAREHOUSE_CAPACITY`，默认 100；
- 账号背包：`ITEM_ACCOUNT_BACKPACK_CAPACITY`，默认 100；
- 个人局内背包：5；
- 满时拒绝移动/创建。

## 规则

- 仓库与背包共用一张表，用 `container` 区分；
- 仓库 ↔ 背包只改 `container`，不复制资产；
- 房间 → 背包创建 `container=backpack` 的账号条目；
- 仓库/背包 → 房间创建 `source_type=warehouse` 的房间道具；
- 房间结束：未消耗归还到原 container，已消耗从账号容器删除。

## 验证

- 仓库 → 背包 → 仓库；
- 账号背包容量上限拒绝；
- 房间 → 背包 → 房间复用同一条账号记录；
- 全量 325 项测试通过。

## 未做

- 仓库/背包删除；
- 转移历史事件/UI；
- 个人背包搜索/排序；
- 容量按规则集覆盖。
