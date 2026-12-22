# 角色主题色去重、AI 生成中状态保持与当前房间故事 Markdown（2026-12-22）

## 一、角色主题色不能重复

- `app/domain/character_theme.py`：
  - `ensure_theme_color(sheet, exclude=...)` 发现已有颜色与 `exclude` 冲突时重新随机；
  - `random_theme_color` 在调色板用尽后继续随机生成未占用的十六进制颜色。
- 房间内去重：
  - `RoomService._assign_unique_room_theme_color` 汇总房间其他角色主题色并在加入、换卡、AI 添加、
    AI 重新生成、房主建房落库时保证颜色不重复；
  - `CharacterAgent` 推荐/AI 创建时，`existing_characters` 与提示词上下文带上已有角色主题色，
    `_existing_theme_colors` 作为排除列表，头像 SVG 与 `theme_color` 同步使用新颜色。
- 角色库去重：
  - `CharacterService.create_character / update_character / retain_from_room` 排除同档案其他角色的主题色；
  - 创建幂等比较在输入未带主题色时忽略自动生成的 `theme_color`。
- 已有数据修复：
  - 新增 `scripts/normalize_character_theme_colors.py`，修复房间/角色库中重复或缺失的主题色；
  - 已对当前服务库执行，共规范 136 个角色的主题色（含当前房间 170 的三个 AI 角色）。

## 二、AI 生成中状态需要保持到真正创建完成

- 旧版等待区 `render()` 每 2.5 秒轮询重绘会重建按钮，之前会把“添加中…/生成中…”提前重置；
  现在改为使用全局 `state.aiAdding` / `state.aiRegeneratingMemberId`：
  - 点击添加 AI：立即置 `aiAdding=true` 并 render，按钮禁用且显示“添加中…”；
  - 轮询 render 期间继续读取该状态，保持“添加中…”；
  - 直到 `POST /ai-members` 真正返回并更新房间视图后，才清除标记并恢复为“添加 AI 玩家”；
  - 重新生成 AI 同理，使用 `aiRegeneratingMemberId` 控制对应 AI 按钮显示“生成中…”，完成后才恢复。
- React 侧 `addingAi` / MemberRow 本地 `busy` 状态本身跨轮询保留，保持“添加中…/生成中…”直到响应返回。

## 三、当前房间故事导出为 Markdown

- 新增脚本 `scripts/export_room_story_markdown.py --room-id <id> [--out <path>]`：
  - 导出房间标题、房间号、故事来源/阶段、规则、标签、筹备模式、标题来源；
  - 导出梗概、开场、节拍、NPC、关键节点、线索、结论、结局、世界书、主角提示、角色要求、GM 内部真相（如有）；
  - 追加本局角色公开信息（姓名/职业/主题色，不含暗线与完整卡）。
- 当前服务库最新房间（170《别相信镜子》）已导出：
  - 文件：`docs/stories/room_170_别相信镜子.md`
  - 当前故事阶段为 draft（准备阶段），文档包含标题、梗概、开场、节拍、NPC、关键节点说明与本局角色公开信息。

## 四、验证

- 新增测试：
  - `test_character_theme_colors_do_not_repeat_in_room_or_library`：房间 4 角色与角色库 3 角色主题色均不重复；
  - `test_legacy_ai_loading_state_survives_polling_rerender`：旧版添加/重新生成按钮状态由全局 state 驱动；
  - `test_p2_evolution` 关闭后台标题 Agent 避免测试竞态。
- 真实模型平台 E2E：`data/golden/eval/platform_feature_map_e2e_20261222.json`（`passed=true`）：
  - 推荐角色主题色 `#e07a5f`、首个 AI 角色 `#4fb3e8`、重新生成后 `#d65db1`，互不重复；
  - `character_avatar_theme_color_ok=true`、`ai_visible_info=true`、
    `ai_regenerate_visible_info=true`、`ai_add_button_busy_label=true`、`ai_add_cursor_waiting=true`。
- 全量测试：**1020 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 161 模块）。
- 前端构建通过；服务已重启：http://127.0.0.1:8904/、http://127.0.0.1:5192/。
