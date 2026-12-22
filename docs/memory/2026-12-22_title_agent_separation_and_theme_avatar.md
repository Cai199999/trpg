# 标题职责归一、角色头像与随机主题色（2026-12-22）

## 一、故事 Agent / KP Agent 不再生成标题

- `StoryGeneratorService`：
  - `generate()` 不再调用 `_generate_title`，标题仅使用调用方传入的用户标题；未提供时使用
    `TITLE_PLACEHOLDER`（未命名故事）；
  - `_draft_with_llm` 的输出 schema 去掉 `title`，只解析 `premise/opening/beats`；
    draft 润色结果不会写入或覆盖标题；
  - 标题字段与叙述中的标题由独立命名 Agent（`TitleAgentService`）负责。
- `StoryStageLLM`：
  - `theme` 阶段的 allowed/required 字段移除 `title`，阶段说明明确“不要生成标题”；
  - 分层生成时模型即使返回 `title` 也会被白名单忽略，run_sheet 保留用户标题/占位标题。
- `RoomService`：
  - 用户标题：固定为唯一标题，并同步 `run_sheet.title`；
  - 预设故事：继续使用内容包模组标题；
  - 生成式故事留空：占位 `未命名故事`，由异步 `TitleAgentService`（仅真实模型可用时）
    从故事公开大纲起名，完成后同步更新房间标题、`run_sheet.title` 与准备阶段说明消息；
  - 无命名模型可用时保持占位标题，不再由故事 Agent 偷偷起标题。
- `prep_synopsis_text`：标题为占位符时只输出“梗概：…”，避免把“未命名故事”写进聊天说明。

## 二、角色 Agent 同时生成头像 + 每角色随机主题色

- 新增领域模块 `app/domain/character_theme.py`：
  - `THEME_COLOR_PALETTE`（12 色）与 `random_theme_color(exclude=...)`；
  - `ensure_theme_color(sheet)`：已有合法 `#rrggbb` 保留，否则随机选择一个写入 `sheet["theme_color"]`；
  - `shade_hex(color, factor)`：头像 SVG 深色底生成。
- `CharacterAgentService`：
  - `_maybe_generate_avatar` 改为生成角色时**自动确保**主题色并在缺少头像时同时生成 SVG 头像；
  - 用户明确要求“生成/换头像”时重新生成头像并保留 `generate_avatar` 工具调用标记；
  - `_generate_avatar` 使用角色 `theme_color` 作为主色（头像与主题色一致），SVG 以 data URI 返回；
  - 推荐角色、AI 角色完整创建、普通角色 Agent 对话均自动获得头像与主题色。
- 全角色覆盖：
  - `RoomService._resolve_character`：预设角色、角色库角色、inline 房间角色都确保主题色；
  - `_normalize_generated_ai_sheet`：AI 角色兜底确保主题色；
  - `CharacterService.create_character / update_character / retain_from_room`：确保主题色；
    `create_character` 幂等比较在输入未带主题色时忽略自动生成的 `theme_color`，避免重复创建；
  - `_character_dict` / 成员视图 `character_theme_color` / AI 公开卡投影 / `get_member_character`
    均透传主题色。
- 前端：
  - 旧版等待区成员头像/卡片边框与名称、角色库头像边框使用 `theme_color`；
  - React `RoomMemberView` 新增 `character_theme_color`，`MemberRow` 头像与角色管理弹窗使用主题色边框；
  - AI 角色公开视图仍隐藏完整属性/暗线，但公开姓名/职业/头像/主题色/摘要。

## 三、验证

- 新增/更新测试：
  - `tests/test_character_agent_persistence_and_ai.py`：
    - 推荐角色自动生成 SVG 头像且 SVG 使用主题色；AI 角色头像/主题色与视图公开字段；
    - 主题色 helper 合法性/保留性测试；
  - 标题与准备相关测试更新为：故事 Agent 不生成/覆盖标题，用户标题优先，标题 Agent 完成后同步；
  - 更新 `test_story_stage_llm.py`、`test_p2_evolution.py`、`test_tag_generation.py` 等适应标题职责变化；
  - 分层注册 `app/domain/character_theme.py`（L3）。
- 全量测试：**1018 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 161 模块）。
- 前端：旧版与 React 构建通过。
- 真实模型平台 E2E：`data/golden/eval/platform_feature_map_e2e_20261222.json`（`passed=true`）：
  - `roleplay_story_recommendation_real`：
    - `character_avatar_present=true`、`character_avatar_theme_color_ok=true`
    - `character_theme_color=#e07a5f`
    - `ai_visible_info=true`、`ai_regenerate_visible_info=true`
  - 功能图谱已更新：31/31 verified。
- 服务已重启：http://127.0.0.1:8904/、http://127.0.0.1:5192/。
