# 2026-12-05 真实游玩时间与发送禁用提示

## 背景

1. 房间右上角 pill 之前显示 `${clock_min}:00 / ${target_min}m`。`clock_min` 是
   剧本内软时钟（每次失败前进 +10 分钟等），不是现实时间；格式还把分钟当小时，
   容易出现 `41:00 / 30m` 这种难懂的值。
2. 玩家反馈“点不了发送”。排查最近一局 CoC（room 4）：`ending.reached`
   （`ending_forgotten`）后房间 `status=ended`，前端按 `canAct` 禁用输入与发送，
   但界面只出现反馈面板和 meta 里的英文 `ended`，没有明确说明，容易被当成 bug。

## 改动

### 后端

- `SessionView` 新增：`started_at`、`ended_at`（带 `Z` 的 UTC ISO 字符串）、
  `elapsed_sec`（真实游玩秒数）。
- `GameRepository.build_view`：
  - 开局前 `elapsed_sec=0`；
  - 进行中按 `utcnow() - started_at` 计算；
  - 已结束或取消时冻结在 `ended_at - started_at`，停留结束页不会继续增长；
  - SQLite 读出的 naive datetime 一律按 UTC 处理（`_as_utc`）。

### 前端

- 右上角改为 `已玩 mm:ss · 目标 30m`；结束后为 `本局 mm:ss · 目标 30m`；
  未开局为 `未开局`。悬停 title 仍保留剧本内时钟。
- 前端以服务端 `elapsed_sec` 为锚点，每 1 秒本地跳动，轮询回来重新校准，
  避免浏览器/服务器时钟偏差；结束或取消后停止跳动。
- `#composer-note`：发送禁用时在输入框上方说明原因：
  - 已结束：显示结局摘要 + 尾声，并提示可提交反馈或保留角色；
  - 已暂停；已取消；GM 主持（应使用右侧「AI 辅助」）。
- 发送中：按钮显示“发送中…”并保持禁用，轮询 render 不会把它重新点亮，
  避免看起来能点却被 `actionSending` 守卫静默忽略。

## 验证

- `tests/test_api_contracts.py::test_session_view_reports_real_playtime`：
  等待区 0 秒、开局后有开始时间、结束后冻结在 120 秒窗口。
- 全量测试：259 passed。
- 真实页面复核：
  - room 4（已结束）：`本局 21:45 · 目标 30m`，提示条显示结局摘要，发送禁用；
  - room 2（进行中）：`已玩 …` 正常递增，发送可用。
