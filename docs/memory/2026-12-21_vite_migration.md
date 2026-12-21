# 前端 Vite 化（第一阶段，2026-12-21）

## 范围

- 保留现有原生 HTML/CSS/JS 单页应用源码位置不变：
  - `app/static/index.html`
  - `app/static/app.js`
  - `app/static/style.css`
  - `app/static/images/`
- 新增 Vite 工程配置：
  - `package.json`（`dev` / `build` / `preview`，devDependency `vite`）
  - `package-lock.json`
  - `vite.config.js`
- `app/static/index.html` 改为 ES module 入口并加 `<base href="/static/" />`，同时保留原 `style.css?v=...` 资源版本串。

## 使用方式

```bash
# 安装前端依赖（已生成 package-lock.json）
npm install

# 开发：Vite dev server（默认 127.0.0.1:5190，/static/ 路径）
# /api 与 /ws 代理到 VITE_API_TARGET（默认 http://127.0.0.1:8900）
npm run dev
# 或覆盖端口/后端地址：
VITE_PORT=5190 VITE_API_TARGET=http://127.0.0.1:8900 npm run dev

# 生产构建：输出到 app/static/dist/（已加入 .gitignore）
npm run build

# 预览构建产物（默认 5191）
npm run preview
```

- 开发访问：`http://127.0.0.1:5190/static/`
- 生产/测试：`app/main.py` 与 `app/portal.py` 的 `/` 通过
  `resolve_frontend_index()` 优先返回 `app/static/dist/index.html`；
  未构建时回退 `app/static/index.html`（ES module + base href 仍可直接由 FastAPI 托管）。
- 构建产物资源路径为 `/static/dist/assets/*`，由现有 `/static` 静态挂载提供。

## 验证

- `npm run build` 成功：产出 `index.html`、压缩 JS/CSS 到 `app/static/dist`；
- Vite dev server（5190 临时启动并停止）：
  - `GET /static/` 200，注入 `/static/@vite/client`；
  - `GET /static/app.js` 200 `text/javascript`；
  - `GET /static/images/coc.svg` 200；
- 前端相关既有契约测试与新增 `tests/test_frontend_vite.py` 通过；
- 当前仍是“Vite + 原生 JS”第一阶段，尚未拆分模块/React；后续可按页面渐进拆分 ES module。
