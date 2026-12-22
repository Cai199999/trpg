# 平台功能图谱（真实 E2E，2026-12-22）

## 一、当前前端形态与服务地址

- 默认（`FRONTEND_MODE=legacy`）仍是 **旧版 HTML/JS 前端**：源码在 `app/static/`，Vite 构建产物在 `app/static/dist/`，由 FastAPI 根路径托管。
- 同时存在 **React 独立前端**（`web/`，React + Vite，与旧版共用同一套 API / 账号 / 房间数据）。开发期通过 `VITE_PORT=5192` 的 Vite dev server 代理到后端。
- 本次验收服务（未占用已登记端口；使用独立 SQLite，避免创建房间时裁剪 `data/trpg.db` 里的既有开发数据）：
  - 旧版 HTML 入口：<http://127.0.0.1:8904/>（`DATABASE_URL=sqlite:///./data/trpg_feature_e2e.db`，`FRONTEND_MODE=legacy`，`TEST_ROOM_LIMIT=0`，PID 文件 `.feature_e2e_8904.pid`）
  - React 入口：<http://127.0.0.1:5192/>（`VITE_API_TARGET=http://127.0.0.1:8904`，PID 文件 `.feature_e2e_5192.pid`）
- 停止方式：按项目约定只按 PID 文件精确停止：
  `kill $(cat .feature_e2e_5192.pid) $(cat .feature_e2e_8904.pid)`。

> 备注：当前为单进程直连模式，未挂 Portal，因此 `/api/v1/auth/demo` 不存在（旧版前端会自动回退到本地 demo 标记，React 的 Demo 按钮会 404）。E2E 使用真实注册链路；Portal（`scripts/dev_up.py`）下 Demo 入口可用。已作为现状记录，未改代码。

## 二、真实 E2E

脚本：`scripts/platform_feature_map_e2e.cjs`（Playwright + Chromium + 真实 `deepseek-flash`，双浏览器上下文覆盖第二玩家）。
报告：`data/golden/eval/platform_feature_map_e2e_20261222.json`（`passed=true`，模型 `story_draft_model=deepseek-flash` / `character_agent_model=deepseek-flash`）。

覆盖并全部通过的 13 个步骤：

1. `health_api`：`/health`、规则目录（coc7e / dnd5e_srd / custom_d100 / d100_core）。
2. `legacy_login_modes`：真实注册登录 → 三模式入口（CoC / DnD / 自定义）→ 进入自定义大厅。
3. `lobby_hub`：快速匹配弹窗（40 个标签）、角色库/局外仓库/好友抽屉、大厅房间标签筛选（40 个）。
4. `create_room_options`：故事来源、主持模式、玩法模式（调查/饰演）选项齐全。
5. `investigation_room_real`：真实模型生成调查模式故事 → 等待区（玩家侧隐藏注入切换与筹备面板）→ 等待区聊天 → 准备/开局 → 真实模型开场与行动叙事（无模型降级提示）→ 侧栏角色/背包/地图/笔记本 → 单条 Agent 输出赞/踩反馈。
6. `preset_host_dm_skip_prep`：预设 + 房主主持人跳过故事筹备直接进入等待区。
7. `roleplay_prep_modal_real`：饰演模式人类 KP 横版筹备弹窗（左右分栏、宽大于高）→ 两次筹备对话 `source=llm_story_prep` → 筹备调用角色 Agent（`source=model`）生成候选角色且 KP 可见暗线 → 发布 → 等待区展示候选角色与 KP 注入策略并可切换。
8. `ending_retain_real`：结束对局 → 赛后分维度评分提交 → 保留角色入库。
9. `items_warehouse_real`：CoC 全预设《黑鸦堡的雨夜》局内个人背包（4 件随身物品）→ 存入账号背包 → 移入仓库 → 移回账号背包（真实 UI）。
10. `host_dm_multiplayer_gm_assist`：双浏览器上下文（KP + 第二玩家真实注册加入）→ 玩家选角色待审批 → KP 批准 → 准备/开局 → 开启行动审批并提交挂起行动 → 人类 KP 真实 AI 辅助回复 → KP 批准执行后双端收到叙事 → 玩家单独行动出现分头场景。
11. `ending_modal_real`：预设《灯塔最后一夜》真实推进至终局节点 → 结局徽标与「读完尾声」入口 → 结局弹窗标题/摘要/尾声。
12. `blueprint_longform_api`：已认证真实 API 验证蓝图阶段驳回/批准、整份批准与锁定、长篇状态机启动/记录/顺序守卫/批准。
13. `react_lobby_modal`：React 独立前端真实注册 → 模式选择 → 大厅 → 建房弹窗含玩法模式（调查/饰演）且无页面错误。

## 三、功能图谱与后续更新

- 功能注册表（手工维护，单一真源）：`docs/architecture/feature_map.json`
- 图谱生成器：`scripts/platform_feature_map.py`
- 生成产物：
  - `docs/architecture/FEATURE_MAP.md`（Mermaid 图谱 + 功能明细 + 步骤证据 + 更新方法）
  - `docs/architecture/feature_map.html`（可离线打开的独立 HTML 可视化图谱，支持搜索与状态筛选）
  - `docs/architecture/feature_map_state.json`（最近一次 E2E 与节点状态快照）
- 当前结果：30 个功能节点 **全部「已验证」**（30/30），13 个 E2E 步骤全部通过。

后续更新流程：

```bash
# 1) 重跑真实 E2E（写入新报告）
NODE_PATH=$(npm root -g) node scripts/platform_feature_map_e2e.cjs \
  http://127.0.0.1:8904 http://127.0.0.1:5192

# 2) 用最新报告刷新功能图谱
.venv/bin/python scripts/platform_feature_map.py update

# 或指定报告 / 仅重新渲染
.venv/bin/python scripts/platform_feature_map.py update --report data/golden/eval/xxx.json
.venv/bin/python scripts/platform_feature_map.py render
```

新增功能时在 `docs/architecture/feature_map.json` 增加节点并绑定 E2E 步骤键（或复用已有步骤），重复上述两步即可更新状态、证据与图谱。
