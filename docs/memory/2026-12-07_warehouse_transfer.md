# 2026-12-07 仓库带入/带出

## 结果

局外仓库从只读升级为可转移资产。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`323 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 带入 | `POST /me/warehouse/{id}/withdraw` |
| 带出 | `POST /me/warehouse/deposit` |
| 服务 | `WarehouseService.withdraw/deposit` |
| 容量 | 带入前检查个人背包 5 件上限 |
| 仓库状态 | `active` / `in_room` / `deleted` |
| 房间结束 | 未消耗仓库道具原样归还；已消耗则从仓库删除 |
| 前端 | 仓库卡片“带入当前房间”；个人道具“存入仓库” |
| 测试 | `tests/test_warehouse_transfer.py` |

## 规则

- 带入：仓库 `active` → 创建房间个人道具，仓库标记 `in_room`；
- 带出：房间个人道具 → 仓库；
  - 来源是仓库：恢复原仓库条目，不新建重复资产；
  - 来源不是仓库：新建 `warehouse_item`；
- 房间道具标记 `transferred`，不再出现在背包；
- 房间结束：
  - 未消耗的仓库道具：仓库恢复 `active`，保留剩余次数；
  - 已消耗的仓库道具：仓库标记 `deleted`；
- 个人背包满时拒绝带入。

## 验证

- 仓库 → 房间 → 仓库，回到同一条仓库记录；
- 房间结束未消耗：仓库 active，次数减少；
- 房间结束已消耗：仓库 deleted；
- 全量 323 项测试通过。

## 未做

- 账号背包（warehouse 与 session 之间的中间层）；
- 仓库上限/删除；
- 个人背包搜索/排序；
- 转移历史 UI。
