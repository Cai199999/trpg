# 调查/饰演模式、KP 注入策略与筹备候选角色（2026-12-22）

对应需求：`docs/memory/2026-12-17_followup_evolution_plan_v6_and_handoff.md` 第十节。

## 一、实现范围

### 1. 玩法模式 `play_mode`

- 领域模块 `app/domain/play_mode.py`：枚举 `investigation`（调查）/ `roleplay`（饰演），旧房间缺少字段时按 `roleplay` 兼容；提示词约束集中在 `STORY_GENERATION_GUIDANCE` / `STORY_PREP_GUIDANCE`。
- `RoomCreateSpec` / `RoomCreateRequest` 增加 `play_mode`，房间 `state_json` 写入 `play_mode`；旧房间通过 `room_play_mode()` 回退饰演。
- 故事生成（`story_generator_service` / `story_stage_llm_service` / `_generated_story_request`）：
  - 调查模式：剥离玩家角色与 party（draft 与正式故事均如此），prompt 要求不假设固定 PR，专注高质量故事梗概、事件因果与线索结构；
  - 饰演模式：保持原有角色高耦合生成，并在筹备约束中要求占位角色可替换。
- draft 记录 `draft_source`（`llm` / `deterministic` / `deterministic_fallback`）与 `draft_model`，避免验收把兜底误当模型结果。

### 2. 背景/暗线注入策略与权限

- 默认值：调查模式不注入（`none`）；饰演模式沿用原行为（AI 主持 `story_agent`，人类 KP `kp`，赛后保留角色 `none`）。
- 人类 KP（房主主持人）可通过 `PUT /api/v1/rooms/{id}/story-injection` 设置全房间注入策略，优先级高于玩法模式默认：
  - 普通玩家调用返回 `STORY_INJECTION_FORBIDDEN`（403），创建/加入时携带的 `story_injection` 也不再生效；
  - KP 支持 `default` 清除覆盖，回落到玩法模式默认；
  - 新加入/换卡角色读取 `state.kp_story_injection`。
- 前端：旧版与 React 均不再向普通玩家展示注入切换；仅人类 KP 在等待区看到「KP 注入策略」选择器。

### 3. 故事筹备 Agent 调用角色 Agent（按需）

- 新增 `PrepCharacterService` 与 `POST /api/v1/rooms/{id}/prep-characters/generate`（房主 KP、准备阶段、按需触发，不自动预生成）；`StoryPrepService.generate_character()` 作为筹备侧调用入口。
- 候选角色保存到房间 `state_json.prep_characters`（故事、暗线、完整角色卡、来源、选用玩家），事件只记录 id/name/source，不写暗线。
- `GET /api/v1/rooms/{id}` 视图与 WebSocket 视图均经 `PrepCharacterService.visible_for_viewer()` 投影：
  - 角色故事：所有房间成员可见；
  - 暗线：KP 始终可见；玩家只有在全部非主持人成员进入准备状态（`ready`）且自己选用该角色后才可见；
  - 完整角色卡 `sheet` 永不下发前端。
- 新增 `POST /api/v1/rooms/{id}/prep-characters/{prep_id}/select`：复用等待区角色校验（拆出 `CharacterService.validate_room_character_sheet`），经 inline 角色装备到玩家座位并记录选用关系；已被其他玩家选用的候选返回 `PREP_CHARACTER_TAKEN`。
- 角色 Agent 兼容模型直接返回扁平角色字段（未包在 `sheet` 内）的输出，避免真实模型偶发格式导致候选角色回退为空模板。

### 4. 前端

- 旧版（`app/static/index.html` / `app.js` / `style.css`）与 React（`web/src`）：
  - 创建房间增加「玩法模式：调查 / 饰演」；
  - 故事筹备改为横版弹窗（左侧对话流，右侧候选角色 + 确定发布）；
  - 等待区新增筹备候选角色列表：KP 可按需生成并查看暗线，玩家可查看故事并选用，未满足可见条件时提示暗线不可见；
  - 房间头部展示当前玩法模式；移除玩家侧注入切换。

## 二、自动化与分层

- 新增 `tests/test_play_mode_story_prep.py`（6 个用例）：模式默认值与旧房间兼容、调查模式生成剥离角色、KP 注入覆盖与玩家拒绝、筹备对话携带模式约束、候选角色生成/选用/暗线可见性与越权、上下文注入模式。
- 更新 `tests/test_story_injection.py`：玩家显式注入不再生效且切换被拒绝。
- 全量回归：**969 passed**；补充前端回归断言后新增 1 个用例（共 7 个）通过。
- 分层：`python scripts/layers.py check` PASS（11 层 / 153 模块）；简图与 `layers.json` 已同步。
- 前端构建：`web`（React）与根目录（legacy Vite dist）均构建通过。

## 三、真实模型验收

脚本：`scripts/play_mode_acceptance.py`；产物：`data/golden/eval/play_mode_acceptance_20261222.json`。

- 模型：`deepseek-flash`（`LLM_PROVIDER=openai_compatible`，未使用 mock）。
- 场景与结果（`passed=true`）：

| 场景 | 关键输出 |
| --- | --- |
| 调查模式生成（CoC 新房间，携带角色「林默」） | `draft_source=llm`、`draft_model=deepseek-flash`；标题《铁锚仓库的潮钟》，`character_name_in_story=false`，房间角色 `story_injection=none` |
| 饰演模式筹备对话（人类 KP 新房间） | `source=llm_story_prep`，回复对灯塔看守人动机给出具体打磨建议 |
| 筹备 Agent 调用角色 Agent 生成候选角色 | `source=model`；角色 Elena Marchetti / 港务处潮汐记录员，故事与暗线完整 |
| 候选角色可见性 | KP 可见暗线；未准备玩家仅见故事、暗线为空且不返回 `sheet` |
| 调查模式筹备对话（人类 KP 新房间） | `source=llm_story_prep`，回复按独立调查事件结构收紧梗概 |
