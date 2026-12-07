# 2026-12-07 节点伴生关键道具

## 结果

关键节点结算时可按配置发放公共关键道具。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`306 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 节点配置读取 | `resolve_node` 读取 `node.key_items` |
| 发放链路 | 引擎触发 → 调用道具 Agent → 写入公共背包 |
| 失败处理 | 写 `item.create_failed`，不阻塞节点推进 |
| 事件 | `item.created`、`a2a.*`、`item.create_failed` |
| 测试 | `tests/test_key_item_grant.py` |

## 配置

```json
{
  "id": "kn_01",
  "key_items": [
    {
      "name": "守夜人的钥匙",
      "description": "一把黄铜钥匙。"
    }
  ]
}
```

- 关键道具自动绑定当前 `node_id`；
- 只进公共背包，无属性、无次数；
- 可选 `clue_id`、`seed`、`description`；
- 生成失败不阻塞节点结算。

## 验证

- 节点结算后公共背包出现配置道具；
- 注入描述的道具被拒绝，写 `item.create_failed`；
- `node.resolved` 仍然写入。

## 下一步

1. 丢弃确认与 `item.discarded`；
2. 前端背包 UI 与双击使用；
3. 把 `key_items` 写进内容包 schema 与示例模组。
