# 预设故事 + 房主主持人（人类 KP + AI 辅助）跳过故事筹备（2026-12-21）

## 行为

当房间同时满足：

- `story_source == "preset"`（预设故事）
- `dm_mode == True`（房主主持人 + AI 辅助）

则：

1. 创建房间后直接视为已发布（按创建时选择的可见性生效），进入等待区，不进入故事筹备抽屉、不调用 `story-chat`、不调用 `publish`；
2. `story_chat` / `publish_gm_room` 对该组合返回 `STORY_PREP_DISABLED`（409）；
3. 不生成/不保存/不注入故事筹备阶段的 `story_brief`、`gm_agreed_synopsis`、`gm_notes` 与 StoryPackage 主持人确认稿；
4. 预设故事自身的 run_sheet / 节点 / 线索 / NPC / 结局仍正常提供；
5. 生成式故事 + 房主主持人仍保留故事筹备阶段；预设 + AI 主持人行为不变。

## 代码位置

- `app/domain/room_state.py`：`should_skip_story_prep()` / `story_prep_enabled()`
- `app/application/room_service.py`：房间创建时设置 `story_prep_skipped`、直接 `published` 与创建可见性
- `app/application/story_prep_service.py`、`app/application/game_service.py`：关闭/拒绝该组合的筹备与发布；start 阶段不注入 `story_brief`
- `app/application/context_service.py`：StoryPackage / story_bible 跳过筹备 brief 注入
- `app/static/app.js`：`startGame` 按 `state.story_prep_skipped` / preset 条件跳过 `openStoryPrep()`

## 验证

- 全量测试：**959 passed**
- 分层检查：PASS（11 层 / 150 模块）
- `npm run build` 成功并重启 Portal/三模式服务与 Vite dev server。
