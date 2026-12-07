# 2026-12-07 房主全队背包视图

## 结果

房主/DM 可查看全队个人道具与公共道具。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`316 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 后端 all_players | `GameService.list_items(..., all_players=True)` |
| 权限 | 仅房主/`_require_host` 可请求全队 |
| 归属名 | 返回 `owner_name` |
| API | `GET /rooms/{id}/items?all_players=true` |
| 前端 | 背包头部「全队 / 我的」切换；卡片显示归属 |
| 测试 | `tests/test_item_all_players.py` |

## 规则

- 玩家默认只看到自己的个人道具 + 公共道具；
- 房主切换「全队」后，看到全队个人道具 + 公共道具；
- 非房主请求 `all_players=true` 被拒绝；
- 全队视图复用同一渲染，个人道具卡片多一行「归属：xxx」；
- 公共道具始终全员可见。

## 验证

- 房主可见自己的、他人的、公共的三类道具；
- 玩家视角看不到他人个人道具；
- 非房主请求全队被拒绝。

## 下一步

1. 拖拽丢弃；
2. 容量展示与上限；
3. 背包搜索/排序。
