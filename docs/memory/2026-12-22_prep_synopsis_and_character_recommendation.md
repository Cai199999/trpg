# 准备阶段故事梗概与饰演模式角色推荐（2026-12-22）

## 一、准备阶段聊天区输出故事梗概

- 新增领域投影 `app/domain/story_briefing.py`：
  - `prep_synopsis_text(run_sheet, state, fallback_title)`：只输出《标题》+公开 `premise`（优先主持人确认的
    `state.story_brief.synopsis`），不含 `gm_truth`/隐藏节点/NPC 秘密。
- 事件写入 `room.chat`（公开 table 频道），payload：
  - `phase="prep_synopsis"`、`from="host_agent"`、`ai=False`（不计入 AI 玩家消息指标）。
  - 作者：AI 主持为 `KP（AI）/DM（AI）/GM（AI）`；人类 KP 主持为 `KP（故事主持）`。
- 触发时机：
  - AI 主持房间（非 `dm_mode`）与预设故事房间创建时由 `RoomService._create_rows` 立即写入；
  - 人类 KP 的生成式故事在 `GameService.publish_gm_room` 发布时写入，使用确认/修改后的 story brief；
  - `state.prep_synopsis_sent` 幂等标记，`ContextService` 将其从 LLM 上下文剥离。
- 展示范围：
  - 准备阶段（`room.status == lobby`）的 `list_messages` 会返回该消息，旧版 `renderWaitingChat` 与 React
    `RoomChat` 直接显示；
  - 开局后 `repository.list_messages` 过滤 `phase=prep_synopsis` 的 `room.chat`，不进入对局行动/讨论消息流
    （事件日志仍保留），因此不破坏 `view.messages[0]` 为开场叙事的既有契约；
  - 聊天文本样式补充 `white-space: pre-wrap` 保留梗概换行。

## 二、饰演模式角色 Agent 接受故事生成角色信息并推荐

- 故事 draft 保留角色资料：
  - `StoryGeneratorService.generate_draft` 在饰演模式把 `full.generate()` 产出的
    `protagonist_profile`、`character_arcs` 深拷贝进 draft（调查模式不保留，保持角色与故事解耦）。
- 新增 `app/domain/story_briefing.py::build_roleplay_character_context`：
  - 仅生成式故事 + `roleplay` 模式启用；预设故事（使用预设角色池）与调查模式返回 `None`；
  - 投影故事生成的主角资料（职业、公开身份、性格、动机、弱点、信念、关系绑定、钩子、公开 NPC 角色）；
  - **过滤**隐藏真相相关字段：不包含 `gm_truth`、`hidden_identity`、`truth_ref`、`personal_cost`、
    `suppressed_pressure`、`fear`、`turning_point`、`stakes`；
  - 产出 `recommended_roles`（来自 `protagonist_profile` 的推荐方向）与 `opening_message`。
- `CharacterService.room_character_form` 返回 `story_context`。
- `CharacterAgentService`：
  - `_build_system_prompt` 在存在 `story_context` 时注入故事角色资料与推荐指令（提示模型给出 1–3 个贴合故事的
    职业/身份方向并生成角色初稿，不得泄露 `gm_truth`）；普通大厅/无故事上下文表单的 prompt 长度与行为不变；
  - `_mock_reply` 增加 `intent="story_recommendation"` 确定性分支，用故事投影生成推荐回复与初稿（仅测试/降级）；
  - 新增 `recommend_for_room(room_id, profile_id)` 与路由
    `POST /api/v1/rooms/{room_id}/character-recommendation`（`RoomCharacterRecommendationRequest`）。
- 旧版前端 `app/static/app.js`：
  - `openCharacterCreate(returnToRoom=true)` 检测到 `story_context` 时自动调用推荐接口，
    在角色 Agent 对话区展示推荐回复与“应用 Agent 建议”按钮；失败时回退展示 `opening_message`。
  - 新建角色弹窗打开期间禁用输入避免与推荐请求竞态；接口返回后恢复。
- React 房间内创建角色入口当前仍按既有提示由旧版创建页承载；推荐接口与旧版弹窗已接通。

## 三、验证

- 新增 `tests/test_prep_synopsis_and_recommendation.py`（5 个用例）：AI 主持梗概消息、人类 KP 发布编辑后梗概、
  饰演模式故事上下文与调查/预设隔离、角色 Agent prompt/推荐接口、前端调用断言。
- 全量测试：**1002 passed**。
- 分层：`scripts/layers.py render` + `check` PASS（11 层 / 160 模块）。
- 前端：旧版 Vite 与 React（`tsc --noEmit && vite build`）均构建通过；服务已重启：
  - http://127.0.0.1:8904/（legacy）、http://127.0.0.1:5192/（React）。
- 真实模型专项验收：`scripts/prep_brief_recommendation_acceptance.py`
  - 产物：`data/golden/eval/prep_brief_recommendation_20261222.json`（`passed=true`，`deepseek-flash`）；
  - 准备阶段聊天区出现 `GM（AI）` 的故事梗概消息（含 `梗概：`，`phase=prep_synopsis`）；
  - `story_context` 含主角/推荐角色且不含 `gm_truth`、`hidden_identity`；
  - 角色 Agent `source=model`，回复给出 3 个贴合故事的角色方向，初稿姓名/职业已填入，可点击应用。
- 真实模型平台 E2E：`scripts/platform_feature_map_e2e.cjs`
  - 报告 `data/golden/eval/platform_feature_map_e2e_20261222.json`：`passed=true`，全部步骤通过；
  - `investigation_room_real`：`prep_synopsis_in_chat=true`；
  - 新增 `roleplay_story_recommendation_real`：`recommendation_source=model`、
    `recommended_role_titles` 非空、回复含贴合故事的角色方向、`sheet_occupation` 填入且
    `apply_suggestion_visible=true`；
  - 功能图谱已从该报告更新：31/31 verified。
