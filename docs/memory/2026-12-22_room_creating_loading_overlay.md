# 创建房间后的虚化房间页与生成中提示（2026-12-22）

## 交互

- 大厅点击“创建房间”并确认后，先显示全屏 `room-creating-overlay`：
  - 背景为虚化的房间页面骨架（顶部栏、左右栏、主内容面板；`filter: blur(7px)` + 半透明遮罩）；
  - 中央卡片带旋转 spinner 与文案“故事正在生成中”，副文案“正在编织梗概、场景与开场，完成后自动进入房间…”。
- 房间创建请求失败时关闭遮罩并把错误 toast 显示回原界面；成功后先渲染房间视图，再关闭遮罩进入房间。
- 防止重复提交：旧版 `state.creatingRoom` 锁；React `creatingRoom` 状态控制遮罩并在 `finally` 复位。

## 实现

- 旧版：
  - `app/static/index.html` 新增 `#room-creating-overlay` 骨架与状态文本；
  - `app/static/style.css` 新增 `.room-creating-overlay/backdrop/spinner/card`、骨架 shimmer 与 spinner 动画（z-index 500）；
  - `app/static/app.js` 新增 `showRoomCreatingOverlay` / `hideRoomCreatingOverlay`，`startGame` 在发起 `POST /api/v1/rooms` 前显示（等待一帧绘制），成功后 `render()` 再隐藏，失败时隐藏并提示。
- React：
  - `web/src/pages/LobbyPage.tsx` 新增 `RoomCreatingOverlay` 组件与 `creatingRoom` 状态，
    `CreateRoomModal` 提交通过 `onCreatingChange(true/false)` 驱动遮罩；
  - `web/src/styles.css` 同步虚化房间骨架/卡片/spinner 样式（z-index 80，高于 modal）。

## 顺带修复

- 真实模型角色 Agent 返回 `skills` 为列表（如 `[{name, value}]`）时，自定义 d100 规则集校验会报 422；
  `CharacterAgentService._merge_sheet` 新增 `_normalize_skill_map` / `_normalize_skill_labels`，
  兼容列表、嵌套值、字符串列表并合并进已有技能表，避免 AI 角色重新生成偶发失败。

## 验证

- 新增前端断言 `tests/test_frontend_vite.py::test_room_creating_overlay_in_legacy_and_react`，
  以及技能归一化单测（`tests/test_character_agent_persistence_and_ai.py`）。
- 全量测试：**1010 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 160 模块）。
- 前端：旧版 Vite 与 React 均构建通过。
- 真实模型平台 E2E：`data/golden/eval/platform_feature_map_e2e_20261222.json`（`passed=true`）：
  - `investigation_room_real`：`creating_overlay_ok=true`、`creating_overlay_visible=true`、
    `creating_overlay_hidden_after_enter=true`、文本含“故事正在生成中”；
  - `roleplay_story_recommendation_real`：`passed=true`、`ai_regenerate_status=200`、
    `ai_regenerate_hidden=true`。
- 服务已重启：http://127.0.0.1:8904/、http://127.0.0.1:5192/。
