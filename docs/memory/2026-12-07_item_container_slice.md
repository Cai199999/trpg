# 2026-12-07 CoC 道具容器垂直切片

## 结果

Item Agent 已接入 CoC 工具与数据库，创建个人/公共道具。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`301 passed`
- 迁移：`0016_item_instances`

## 已落地

| 能力 | 位置 |
| --- | --- |
| `ItemInstance` 表 | `app/infrastructure/db/models.py` |
| 迁移 | `migrations/versions/0016_item_instances.py` |
| 仓储 | `GameRepository.create_item/list_items/get_item/update_item` |
| CoC 工具 | `item_agent_create` |
| 玩家视角 | `GET /rooms/{id}/items?profile_id=` |
| 事件 | `item.created` + `a2a.requested/responded/feedback` |
| 测试 | `tests/test_item_instances.py` |

## 规则

- `session_item` 只能进个人背包，必须有获得者；
- `key_item` 只能进公共背包，必须绑定 `node_id`/`clue_id`；
- 个人道具 `uses_remaining` 为整数；关键道具为 `null`；
- `item.created` 个人事件只对获得者可见，公共事件全员可见；
- 道具 Agent 生成失败不落库，并写 A2A 失败/反馈事件。

## 数据模型

`item_instance`：

- `room_id`、`owner_profile_id?`、`container`；
- `item_type`、`name`、`description`、`uses_remaining`；
- `effects_json`、`visibility`、`node_id`、`clue_id`；
- `source_type/source_id`、`status`、时间戳。

## 未做

- `use_item` 与次数扣减；
- 效果应用与效果账本；
- 丢弃/消耗/退出回滚；
- 前端背包 UI 与双击使用；
- 节点伴生发放。

## 下一步

1. `use_item`：双击使用、次数 -1、写 `item.used`；
2. 道具效果接入 `EffectService` 账本；
3. 退出/硬核死亡回滚与清空；
4. 前端个人/公共背包。
