# 2026-12-07 背包 UI

## 结果

角色侧栏新增背包，个人/公共道具可视化并可操作。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`309 passed`
- 前端语法检查：`node --check app/static/app.js` 通过

## 已落地

| 能力 | 位置 |
| --- | --- |
| 背包区块 | `app/static/index.html`：`side-backpack-view` |
| 公共/个人分组 | `backpack-public`、`backpack-personal` |
| 渲染与交互 | `app/static/app.js`：`renderBackpack` / `useBackpackItem` / `discardBackpackItem` |
| 样式 | `app/static/style.css`：`.backpack-*` |
| 接口 | `GET /items`、`POST /items/{id}/use`、`POST /items/{id}/discard` |
| 契约测试 | `tests/test_api_contracts.py` 增加背包 DOM/脚本断言 |

## 交互

- 双击道具卡片使用；
- 卡片按钮：使用；个人道具额外有丢弃；
- 丢弃前 `window.confirm`，确认后不可撤销；
- 显示名称、描述、次数、效果表达式；
- 公共道具只读，无丢弃按钮；
- 使用后显示“使用成功：掷出 X，实际 +Y”；
- WebSocket 事件触发 `refresh()` 后自动刷新背包。

## 未做

- 多角色/多人背包视角；
- 拖拽丢弃（当前为按钮 + 确认）；
- 内容包 `key_items` schema 与示例模组；
- 背包搜索/排序/容量展示。

## 下一步

1. 内容包 `key_items` schema 与示例；
2. 通用 `grant_item`；
3. 多角色背包视角与更好的空状态。
