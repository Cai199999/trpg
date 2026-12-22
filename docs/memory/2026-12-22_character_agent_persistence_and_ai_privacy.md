# 角色 Agent 输出持久化、角色去重与 AI 玩家角色隐私（2026-12-22）

## 一、角色 Agent 输出保留与故事推荐只生成一次

- 角色 Agent 房间内会话按 `room_id + profile_id` 持久化在
  `room.state_json["character_agent_sessions"]`（不新增迁移表）：
  - 保存 `messages`（对话）、`agent_sheet`（最近一次建议角色卡）、`recommendation_generated`、
    `recommendation_source`、`updated_at`；
  - `CharacterAgentService.chat`（同步）与 `_stream_events`（流式）在房间内对话结束后保存；
  - `recommend_for_room` 首次生成故事推荐角色后写入会话，后续请求检测到
    `recommendation_generated` 直接返回 `cached=true`，不再调用模型；
  - 普通对话（含 SSE 流式）更新同一会话，关闭再打开继续保留之前对话与最新建议卡。
- 安全隔离：
  - `room_character_form` 只返回当前 `profile_id` 的 `character_agent_session`；
  - `GameService._build_view` 从房间视图 `state` 中弹出 `character_agent_sessions`；
  - `ContextService` 将 `character_agent_sessions` 作为内部字段从 LLM 上下文剥离；
  - `_finalize_generated_story` 在故事 finalize 时保留会话字段。
- 旧版前端 `openCharacterCreate(returnToRoom=true)`：
  - 打开时若 `character_agent_session.messages` 存在，直接恢复对话与 `agent_sheet`，显示“应用 Agent 建议”，
    不再触发推荐请求；
  - 无会话且存在 `story_context` 时才首次请求 `/character-recommendation`；
  - 推荐请求期间禁用输入，携带 token 防止旧请求覆盖新弹窗。

## 二、不同角色之间不能重复

- 新增房间级唯一校验：
  - `RoomService._room_character_name_taken` 汇总房间角色 + 其他玩家推荐会话中的角色名（忽略大小写）；
  - 玩家加入（inline/library）与换卡保存时重名返回 `CHARACTER_DUPLICATED`（通用提示，不泄露 AI 隐藏名）；
  - 角色 Agent 推荐/创建 AI 角色时把 `existing_characters` 放入提示词，并在返回后校验/自动避开重名；
  - Mock 角色 Agent（`_mock_story_recommendation` / `_mock_ai_character`）使用确定性唯一命名；
  - 真实模型返回重名时重试/追加唯一后缀兜底，保存阶段仍有房间级重名校验。
- 筹备候选角色生成使用独立 intent（`prep_character_generation`），不占用主持人自己的角色 Agent 会话/角色名。

## 三、AI 玩家角色交给角色 Agent 完整创建、房主不可见、可重新生成

- 生成式故事房间：
  - `RoomService.add_ai_member` 不再写入占位角色，直接调用
    `CharacterAgentService.create_ai_character_for_room` 交给角色 Agent 完整创建（姓名、职业、背景/故事、
    暗线、属性与技能；mock 有确定性完整兜底；真实模型走同一提示与约束）；
  - 生成式故事禁止房主传 `character` 指定/调整 AI 角色（预生成角色仍返回 `PRESET_POOL_STORY_ONLY`，
    其他来源返回 `AI_CHARACTER_MANAGED`）。
  - 预设故事 AI 仍从该房间预设角色池自动分配；池用尽仍保留占位。
- 房主不能手动调整 AI 玩家角色：
  - `update_ai_member_character` 统一返回 `403 AI_CHARACTER_MANAGED`（提示使用重新生成）。
- 房主不可见 AI 玩家角色内容：
  - `GameService._member_views` 对生成式故事且查看者为房主/无 profile 的 AI 成员做隐藏投影：
    `display_name="AI 同伴 {seat_no}"`、`character_name=""`、`character_avatar=null`、
    `character_hidden=true`、`pending_character` 按真实完整度；
  - `get_member_character` 对 AI 成员返回 `403 AI_CHARACTER_HIDDEN`；
  - 生成式 AI 的地图 token 名使用 `AI 同伴 {seat_no}`，`member.joined` 事件不写角色名；
  - 其他玩家视图暂保留原有公开信息。
- 房主可重新生成当前 AI 角色：
  - 新增路由 `POST /api/v1/rooms/{room_id}/ai-members/{member_id}/regenerate`
    （`AIMemberRegenerateRequest{profile_id}`）+ `RoomService.regenerate_ai_member_character`：
    - 生成式故事：再次交给角色 Agent 完整创建，提示词中把旧角色也列为已有角色以避免复用旧姓名/概念，
      更新角色快照与 token，保持隐藏；
    - 预设故事：从房间预设角色池选择其他未被占用角色轮换；
    - 事件 `member.character_changed` 只含 `regenerated=true` 与座位名。
- 前端（旧版 + React）：
  - 旧版等待区 AI 成员卡片新增“重新生成角色”按钮（`regenerateAiMember`），移除 AI 角色手动选择/编辑路径；
    AI 角色卡显示“角色内容不可见”；添加 AI 的 toast 提示由角色 Agent 完整创建且内容不可见；
  - React `RoomMemberView` 新增 `character_hidden`，`MemberRow` 显示“角色内容不可见”，主机可点击
    “重新生成角色”（`web/src/api/lobby.ts::regenerateAiMember`）。

## 四、验证

- 新增/扩展测试：
  - `tests/test_character_agent_persistence_and_ai.py`：推荐只生成一次与缓存、SSE/普通对话持久化、
    跨玩家推荐不重名、AI 完整创建与隐藏、手动调整 403、重新生成换名、DM 房主不可读 AI 卡、
    调查模式 AI 创建、API 路由与前端断言；
  - 更新 `test_preset_pool_isolation.py`、`test_room_character_and_title.py`、
    `test_sleepless_castle.py`、`test_character_retain_ai.py`、`test_play_mode_story_prep.py`、
    `test_tag_generation.py` 以符合新语义。
- 全量测试：**1008 passed**。
- 分层：`scripts/layers.py render` + `check` PASS（11 层 / 160 模块）。
- 前端：旧版 Vite 与 React（`tsc --noEmit && vite build`）构建通过；服务已重启：
  - http://127.0.0.1:8904/、http://127.0.0.1:5192/。
- 真实模型专项验收：`scripts/prep_brief_recommendation_acceptance.py`
  - `data/golden/eval/prep_brief_recommendation_20261222.json`（`passed=true`，`deepseek-flash`）；
  - 推荐 `source=model`，回复给出 3 个贴合故事角色方向与初稿。
- 真实模型平台 E2E：`scripts/platform_feature_map_e2e.cjs`
  - 报告 `data/golden/eval/platform_feature_map_e2e_20261222.json`：`passed=true`，全部步骤通过；
  - `roleplay_story_recommendation_real` 证据：
    - `recommendation_source=model`
    - `conversation_restored=true`、`reopened_apply_visible=true`
    - `recommendation_request_count=1`、`recommendation_cached=true`
    - `ai_added_status=200`、`ai_character_hidden=true`
    - 手动修改返回 `manual_ai_edit_status=403` / `manual_ai_edit_error=AI_CHARACTER_MANAGED`
    - 重新生成 `ai_regenerate_status=200`、`ai_regenerate_hidden=true`
  - 功能图谱已从该报告更新：31/31 verified。
