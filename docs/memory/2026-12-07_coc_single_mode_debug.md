# 2026-12-07 CoC 单模式调试

## 目标

先把 CoC 从 DnD / 自定义中单独拎出来，用独立进程、独立数据库调试，
确认所有对外链路只暴露 CoC。

## 隔离口径

- `APP_MODE=coc`
- `MODE_DATABASE_URL` 指向独立 SQLite（冒烟脚本使用临时库）
- 只创建/暴露 `coc` 档案
- 规则目录只返回 `coc7e`
- 内容包目录只返回 `ruleset_id=coc7e`
- DnD / 自定义内容包模块摘要返回 `MODE_DEPLOYMENT_MISMATCH`
- 仓库/背包按 `profile_id` 隔离
- 不启动端口、不连接共享 MySQL/Redis/MinIO

## 代码改动

| 能力 | 位置 |
| --- | --- |
| 规则目录按部署模式过滤 | `app/api/routes.py::list_rulesets` |
| 内容包目录按部署模式过滤 | `app/api/routes.py::list_content_packs` |
| 其他模式模块摘要拒绝 | `app/api/routes.py::get_module_summary` |
| 注册只创建当前模式档案 | `app/application/auth_service.py` |
| 公共道具相关角色可见性 | `app/domain/item_visibility.py` |
| 测试 | `tests/test_mode_isolation.py`、`tests/test_item_visibility.py` |
| 单模式冒烟脚本 | `scripts/coc_smoke.py` |
| 双人回归脚本 | `scripts/coc_two_player.py` |
| 真实端口 E2E | `scripts/coc_live_e2e.py` |
| 浏览器冒烟 | `scripts/coc_browser_smoke.py` |
| Portal 浏览器冒烟 | `scripts/portal_browser_smoke.py` |
| CoC 调试端口 | `127.0.0.1:8901`（已登记） |
| Portal 调试端口 | `127.0.0.1:8900`（已登记，展示三模式） |

## 冒烟命令

```bash
.venv/bin/python scripts/coc_smoke.py
.venv/bin/python scripts/coc_two_player.py

# 真实端口（先启动 8901）
.venv/bin/python scripts/coc_live_e2e.py
.venv/bin/python scripts/coc_browser_smoke.py
.venv/bin/python scripts/portal_browser_smoke.py
```

脚本验证：

- 只暴露 CoC 档案，注册也只创建 CoC 档案；
- 规则/内容包只有 CoC；
- DnD 建房被拒绝；
- CoC 建房、开局、行动、面板、仓库、结束、保留角色全链路通过；
- 两个账号各自 CoC 档案，可加入同一房间、准备、开局、行动；
- 公共关键道具双方可见，玩家二可使用并写 `item.used`；
- 绑定节点的公共道具只对节点参与者可见/可用，未参与者不可见；
- WebSocket 只推送新事件，不推送 DM 频道；
- 重连返回同一房间；
- 玩家二不能读取房主档案仓库；
- 冒险次数累计；
- 其他档案仓库返回 404；
- 真实端口 8901：HTTP + WebSocket 双人回归通过；
- 真实浏览器：登录门 → 单一 CoC 模式卡 → CoC 大厅 → 建房弹窗；
- 模式隔离靠独立进程/独立库，不靠隐藏入口；
- Portal 8900 显示 CoC / DnD / 自定义三个入口；
- 切换模式入口保留，CoC 服务仍独立运行在 8901；
- Portal 浏览器冒烟：三模式入口可见、CoC 可进入、切换模式仍显示三入口。

## 结果

`[PASS] CoC 单模式冒烟通过`、`[PASS] CoC 单模式双人回归通过`，
全量测试 `382 passed`。

## 未做

- 独立进程 + 端口常驻调试（需先在 `~/Workspace/RESOURCES.md` 登记端口）；
- 按模式裁剪规则引擎注册表（目前靠房间/档案校验拒绝其他模式）。
