# 2026-12-07 背包容量

## 结果

个人局内背包容量与公共背包无上限已落地。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`317 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 配置 | `ITEM_PERSONAL_CAPACITY`，默认 5（对应首次演进文档“带入最多 5”） |
| 校验 | `item_agent_create` / `grant_item` 创建个人道具前检查 |
| 公共背包 | 无上限，不受个人容量影响 |
| 容量返回 | `items_payload.capacity`：`personal_used/personal_limit/public_limit=null` |
| 前端 | 背包显示 `个人 x/5 · 公共无上限`；全队视图显示每人上限 |
| 测试 | `tests/test_item_capacity.py` |

## 规则

- 只统计 `status=active` 的个人道具；
- 消耗/丢弃后释放容量；
- 个人背包满时拒绝创建，错误提示“个人背包已满（上限 N）”；
- 公共关键道具不受个人容量限制；
- 容量按获得者计算，不按账号/房间总量。

## 验证

- 上限 2 时，前两件成功，第三件拒绝；
- 公共道具在个人满时仍可创建；
- 丢弃一件后可以继续创建；
- `items_payload` 返回正确的 used/limit。

## 下一步

1. 拖拽丢弃；
2. 背包搜索/排序；
3. 容量上限按规则集/内容包可配置。
