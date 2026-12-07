# 2026-12-07 内容包 key_items schema

## 结果

`key_items` 已进入 CoC run sheet schema，并在示例模组落地。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`310 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| run sheet schema | `app/content/packs/core_coc7e/schemas/run_sheet.schema.json` |
| 示例 | `the_thirteenth_bell.json` 的 `kn_04.key_items` |
| 字段说明 | `docs/spec/12_nodes_difficulty_reconnect.md` |
| 测试 | `tests/test_content_packs.py` |

## 字段

```json
{
  "name": "钟腹刻名拓片",
  "description": "从钟腹内壁拓下的名字，墨迹还没干。",
  "clue_id": "clue_04",
  "seed": 7
}
```

- `name` 必填；
- `description` 可选，最长 300；
- `clue_id` 可选，用于绑定线索；
- `seed` 可选，用于可复现生成；
- 节点结算时自动绑定当前 `node_id`。

## 可见性修复

发现公共 `item.created` 事件会把 `node_id`/`source_id` 带进玩家可见 payload，
触发 eval harness 的 node_leaks 断言。

修复：

- `GameRepository.item_to_dict` 默认只输出玩家可见字段；
- `node_id`、`clue_id`、`source_type`、`source_id` 仅在
  `include_internal=True` 时返回；
- 玩家 API、`item.created`、`item.discarded` 不再泄露节点 ID。

验证：`node_leaks == 0`，全量测试通过。

## 下一步

1. 通用 `grant_item`；
2. 多角色背包视角；
3. 拖拽丢弃与容量展示。
