# 独立 React 前端层演进计划（2026-12-21）

> 目标：在**不影响当前平台运行、不修改 `app/static` 旧前端**的前提下，建设独立 React 前端层，
> 最终通过配置/环境变量实现旧前端与 React 前端的无缝切换与随时回退。

## 一、硬约束

1. **独立目录**：新前端全部放在 `web/`，拥有自己的 `package.json`、Vite 配置、源码与构建产物 `web/dist/`；不修改 `app/static/index.html`、`app/static/app.js`、`app/static/style.css`。
2. **接口复用**：React 只通过现有 REST `/api/v1/*`、WS `/ws/rooms/{room_id}`、SSE `/api/v1/rooms/{id}/actions/stream` 与 `/api/v1/me/characters/chat/stream` 与后端交互，不改变后端业务语义。
3. **兼容现有登录态**：复用 `localStorage["trpg.auth.token"]`、`trpg.demo`，请求继续带 `Authorization: Bearer`、`X-Mode`，确保用户切前端无需重新登录。
4. **切换不破坏旧版**：默认 `FRONTEND_MODE=legacy`，旧前端行为不变；仅当显式设置 `FRONTEND_MODE=react` 且 `web/dist/index.html` 构建存在时，根路径 `/` 才切到 React；构建缺失自动回退旧前端。
5. **开发期隔离**：React dev server 使用未登记且空闲端口（默认 `5192`），代理 `/api`、`/ws`、`/health` 到 Portal `8900`，不影响现有 Vite（5190）、Portal（8900）与三个模式服务。
6. **不提交构建与依赖产物**：`web/node_modules/`、`web/dist/` 加入 `.gitignore`；只提交源码、配置与 lockfile。

## 二、技术方案

### 1. 技术栈
- Vite + React + TypeScript
- React Router（BrowserRouter；后端在 `react` 模式下提供 SPA fallback）
- Zustand 轻量状态（登录态、档案、模式、大厅、房间）
- 原生 `fetch` API 封装（错误码、Token、`X-Mode`）；后续补 WebSocket Hook 与 SSE 解析器
- 独立设计 tokens + CSS（不使用旧 `style.css`，也不影响旧样式）

### 2. 目录结构（目标形态）

```text
web/
  package.json / package-lock.json
  vite.config.ts
  tsconfig.json
  index.html
  src/
    main.tsx / App.tsx
    api/
      http.ts        # request + Token + X-Mode
      types.ts
      auth.ts
      lobby.ts
      rooms.ts
      ws.ts          # 后续阶段
      sse.ts         # 后续阶段
    stores/appStore.ts
    pages/
      AuthPage.tsx
      ModePage.tsx
      LobbyPage.tsx
      RoomPage.tsx
    components/
    styles.css
```

### 3. 后端切换机制（已落地的安全骨架）

- `app/config.py`：
  - 新增配置 `frontend_mode: str = "legacy"`（环境变量 `FRONTEND_MODE`）与 `web_dist_dir = BASE_DIR / "web" / "dist"`；
  - `resolve_frontend_index()`：`react` 模式且 `web/dist/index.html` 存在时返回 React 入口；否则回退 `app/static/dist/index.html` → `app/static/index.html`；
  - `resolve_frontend_assets_dir()`：仅 `react` 模式且 `web/dist/assets` 存在时返回挂载目录。
- `app/main.py` / `app/portal.py`：
  - `react` 模式下额外挂载 `/assets` 并提供 SPA fallback（`/api`、`/ws`、`/static`、`/assets` 前缀不拦截）；
  - `/static` 挂载保持不变，旧前端可通过 `FRONTEND_MODE=legacy` 或直接访问旧静态资源回退；
  - 入口 HTML 与 `/static`、`/assets` 继续 `no-cache`，避免切换后缓存旧壳。

### 4. 无缝切换流程

```bash
# 1) 构建独立 React 前端
cd web && npm ci && npm run build

# 2) 切换到 React 前端（重启后端进程）
FRONTEND_MODE=react .venv/bin/python scripts/dev_up.py

# 3) 回退旧前端
.venv/bin/python scripts/dev_up.py   # 默认 FRONTEND_MODE=legacy
```

- 开发期：`cd web && npm run dev`（默认 `http://127.0.0.1:5192/`，代理 8900）；
- 切换只影响入口 HTML 与 `/assets`，不改数据库、API、WS/SSE 与三模式服务；
- 回退只需恢复 `FRONTEND_MODE=legacy` 并重启，旧前端仍在 `app/static` 不受影响。

## 三、阶段计划与验收

### Phase 0：脚手架与认证/模式/大厅闭环（当前）
- 新建 `web/` 独立工程；
- 实现登录/注册/demo、账号档案加载、模式选择、大厅加载与房间创建（预设/生成入口基础表单）；
- API 封装复用现有 Token 与 `X-Mode`；存储键兼容旧前端；
- 独立现代化样式与布局（深色主题 + 卡片/网格/响应式）。
- 验收：`npm run build` 通过；`tsc --noEmit` 通过；通过 Vite dev 代理登录 demo、加载模式与大厅、创建房间成功；旧前端全量测试不回归。

### Phase 1：大厅与房间准备完整化
- 房间搜索/标签筛选/快速匹配/创建弹窗全字段（可见性、难度、时长、主持模式、预设/生成、冒险设想）；
- 等待区：成员列表、角色选择/创建（复用现有角色表单接口）、审批、准备、开始、AI 玩家添加、准备聊天；
- 房间准备阶段故事筹备（生成式故事 + 人类 KP 仍保留；预设 + 人类 KP 按已实现规则跳过）。

### Phase 2：对局核心
- 房间视图获取、消息列表、WebSocket 事件增量刷新、行动输入与 SSE 流式叙事；
- 问题/选项/终局选择、引导提示、骰子动画、战斗/重伤 HUD 基础版；
- 建立 React 侧 `ws.ts` / `sse.ts` 与错误恢复/重连。

### Phase 3：复杂交互对齐
- 2D/3D 地图、分头场景、公共/个人背包、仓库、笔记本、GM 辅助与审批、GM 密语、反馈（消息赞踩/原因标签/赛后反馈）、角色创建 Agent 流式对话、保留角色；
- 逐项对照旧前端行为清单与 API 契约。

### Phase 4：切换与清理准备
- Playwright/手工逐流程回归（含预设+人类 KP 跳过筹备、生成故事筹备、多人轮换、WebSocket 重连、SSE 流）；
- 在 `FRONTEND_MODE=react` 下真实模型冒烟（新房间登录→建房→准备→行动）；
- 更新 README/部署说明；`legacy` 保留至少一个版本作为回退；确认无问题后再决定是否隐藏旧入口。

## 四、测试策略

- 后端：现有全量 pytest（当前 959 passed）+ 新增 `resolve_frontend_index` react/legacy 回退测试；
- 前端：`web` 内 `tsc --noEmit` + `vite build`；后续补 Vitest/React Testing Library 与 Playwright E2E；
- 兼容：现有 `tests/test_frontend_vite.py`、`tests/test_api_contracts.py` 等旧前端静态契约测试继续通过，证明未影响当前平台；
- 逐阶段验收记录写入 `docs/memory/`。

## 五、风险与回退

| 风险 | 处理 |
| --- | --- |
| React 版功能遗漏导致切换后不可用 | 按 Phase 逐页对齐，旧前端始终保留，`FRONTEND_MODE=legacy` 一键回退 |
| API 契约误用（X-Mode/Token/Portal 代理） | http 封装统一处理；联调用 Portal 8900 与三模式服务验证 |
| SPA 深链接 404 | `react` 模式下 FastAPI 提供 SPA fallback，排除 api/ws/static/assets |
| 端口冲突 | React dev 默认 5192，启动前查 `~/Workspace/RESOURCES.md` 与 `ss -ltn` |
| 样式/布局回归 | 新前端独立 CSS tokens，不复用旧全局样式；按页面截图/手工验收 |

## 六、当前进度（2026-12-21）

- [x] 演进计划文档（本文件）
- [x] 后端 `FRONTEND_MODE` 切换骨架 + 入口回退 + `/assets` 挂载 + SPA fallback（默认 legacy，不影响现有平台）
- [x] `web/` 独立 React + TypeScript + Vite 工程脚手架
- [x] 登录/注册/demo、模式选择、大厅与创建房间基础闭环
- [x] `web/` 类型检查与构建通过；React dev 预览已启动在 `http://127.0.0.1:5192/`（代理 8900）
- [x] 预案：后端 `FRONTEND_MODE` 默认 legacy；react 模式入口/`/assets`/SPA fallback 与构建缺失回退已测试
- [x] Phase 1 核心（等待区）：成员列表、角色选择（预设/角色库）、角色审批、准备/开始/取消、添加 AI 玩家、准备聊天、生成式故事筹备与发布
- [ ] Phase 1 余项：大厅标签筛选/快速匹配完整化、角色新建/导入完整表单
- [x] Phase 2 核心：对局消息流、WebSocket 事件增量刷新与重连、行动 SSE 流式叙事、问题/暗线应答、终局选择、行动建议/换一种写法、讨论、基础状态展示
- [x] Phase 3 第一批：背包（使用/公开/丢弃）、GM 辅助与审批/旁白发送、消息反馈（赞踩+原因标签）、笔记本、骰子检定浮层、赛后房间评价
- [x] Phase 3 第二批：2D/3D 区域与网格地图、区域详情、分头场景列表/加入/归队、角色面板、战斗/重伤 HUD 与快捷行动
- [x] Phase 3 收尾：角色库（列表/收藏/删除/JSON 导入/角色 Agent 流式创建）、局外仓库与账号背包转移/删除/历史、房间道具存仓库、好友占位
- [x] Phase 4 第一批：手动角色表单创建、`FRONTEND_MODE=react` 临时 Portal（8904）切换冒烟（React 根入口/`/assets`/demo 登录/portal modes 均 200）、构建缺失回退旧前端（8905）验证通过
- [x] Phase 4 真实模型 React E2E 冒烟（Playwright）：demo 登录 → 模式选择 → 大厅 → 创建预设房间 → 等待区 → 开始 → 真实 deepseek-flash 行动 → WS 事件（3 次）→ 返回大厅 → 预设+房主主持人跳过故事筹备；通过并保存产物 `data/golden/eval/react_frontend_e2e_20261221.json`
- 注：SSE 接口经过 Portal 返回 `text/event-stream` 且前端具备流式预览与普通行动回退；本次真实模型响应未观察到 `delta` 帧（仅 `done`），非 React 链路阻塞
- [x] Phase 4 正式切换：`.env` 写入 `FRONTEND_MODE=react` 并重启 Portal/三模式服务；根路径已返回 React 构建入口（`/assets/*`），同时旧前端 `/static/index.html` 仍可访问
- [x] 切换后 Playwright 真实模型 E2E（http://127.0.0.1:8900）通过：登录/模式/大厅/建房/等待/开始/真实行动/WS/预设+房主主持人跳过筹备，产物 `data/golden/eval/react_frontend_e2e_switched_20261221.json`
- 回退：`.env` 改回 `FRONTEND_MODE=legacy`（或删除）并 `dev_up.py --stop && dev_up.py`；数据/账号/房间不迁移
- 注：`tests/conftest.py` 固定测试环境 `FRONTEND_MODE=legacy`，避免本机 .env 已切 React 时旧前端契约测试误判
- [ ] Phase 4：E2E 与 `FRONTEND_MODE=react` 切换验收

## 切换记录：2026-12-21 已切回旧前端

- 按用户决定，`.env` 已改回 `FRONTEND_MODE=legacy` 并重启 Portal/三模式服务；
- 已验证：Portal 根路径 `/` 返回旧前端（非 React root），`/static/index.html` 200，`/health` 200；
- React 工程与 `web/dist` 保留，后续可随时再次 `FRONTEND_MODE=react` 切换验证。
