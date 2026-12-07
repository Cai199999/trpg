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
| 测试 | `tests/test_mode_isolation.py` |
| 单模式冒烟脚本 | `scripts/coc_smoke.py` |

## 冒烟命令

```bash
.venv/bin/python scripts/coc_smoke.py
```

脚本验证：

- 只暴露 CoC 档案；
- 规则/内容包只有 CoC；
- DnD 建房被拒绝；
- CoC 建房、开局、行动、面板、仓库、结束、保留角色全链路通过；
- 冒险次数累计；
- 其他档案仓库返回 404。

## 结果

`[PASS] CoC 单模式冒烟通过`，全量测试 `379 passed`。

## 未做

- 独立进程 + 端口常驻调试（需先在 `~/Workspace/RESOURCES.md` 登记端口）；
- 按模式裁剪规则引擎注册表（目前靠房间/档案校验拒绝其他模式）。
