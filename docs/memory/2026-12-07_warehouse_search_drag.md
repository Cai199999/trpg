# 2026-12-07 公共背包搜索、局外仓库搜索与拖拽丢弃

## 结果

三件事已落地：

1. 公共背包搜索；
2. 局外仓库只读 + 搜索；
3. 个人道具拖拽丢弃。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`320 passed`
- 前端语法：`node --check app/static/app.js` 通过

## 公共背包搜索

- 输入框：`backpack-search`；
- 仅过滤公共背包（个人背包保持完整）；
- 同时匹配名称与描述；
- 空结果提示“没有匹配的公共道具”。

## 局外仓库

| 能力 | 位置 |
| --- | --- |
| 表 | `warehouse_item`（账号级，不绑角色） |
| 迁移 | `0017_warehouse_items` |
| 仓储 | `create_warehouse_item / list_warehouse_items` |
| 服务 | `WarehouseService` |
| API | `GET /api/v1/me/warehouse?q=` |
| 前端 | 顶部仓库按钮 + 抽屉搜索 |
| 测试 | `tests/test_warehouse.py` |

搜索匹配名称与描述；当前只读，存入/带出后续接入。

## 拖拽丢弃

- 个人道具卡片 `draggable=true`；
- 拖到 `backpack-trash` 区域高亮；
- 松手后走现有丢弃确认；
- 公共道具不可拖拽；
- 仍保留“丢弃”按钮作为无障碍替代。

## 验证

- 仓库名称/描述搜索；
- 仓库 API 搜索；
- 公共背包过滤；
- 静态契约包含新 DOM 与脚本；
- 全量 320 项测试通过。

## 未做

- 仓库存入/带出与转移矩阵；
- 个人背包搜索/排序；
- 容量按规则集覆盖。
