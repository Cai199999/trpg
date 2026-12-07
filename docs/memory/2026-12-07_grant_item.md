# 2026-12-07 通用 grant_item

## 结果

奖励/事件类道具可直接发放，不经过生成模型。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`314 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| CoC 工具 | `grant_item` |
| 校验 | 个人/公共容器、获得者、关键道具绑定、效果结构 |
| 事件 | `item.created` |
| 测试 | `tests/test_grant_item.py` |

## 规则

- `session_item` → 个人背包，必须有获得者；
- `key_item` → 公共背包，必须绑定 `node_id` 或 `clue_id`；
- 关键道具不能带 `effects`；
- `effects` 必须是 `{path, op, value|value_expr}` 结构；
- 个人道具 `uses` 默认 1，必须 >=1；
- 公共道具 `uses_remaining=null`；
- 玩家可见 payload 不包含 `node_id`/`source_id`。

## 与 item_agent_create 的区别

- `item_agent_create`：调用道具 Agent 生成名称/描述，用于故事内自然产出；
- `grant_item`：直接按参数发放，用于奖励、事件、引擎补偿，确定性更强。

## 验证

- 个人道具带效果发放成功；
- 公共关键道具发放成功；
- 关键道具缺绑定 / 带效果被拒绝；
- 关键道具不能进个人背包。

## 下一步

1. 多角色/多人背包视角；
2. 拖拽丢弃与容量展示；
3. 将 `grant_item` 接入任务奖励/事件配置。
