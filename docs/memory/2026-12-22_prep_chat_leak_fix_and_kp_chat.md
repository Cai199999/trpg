# 准备阶段 KP 说明泄漏修复与准备阶段 KP(AI) 对话（2026-12-22）

## 一、创建房间后 KP 说明泄漏修复

- 原因：`StoryGeneratorService.generate` 在调查模式下把内部生成指令
  `story_generation_guidance("investigation")` 直接拼进了公开 `premise`：
  「本局为调查模式：不要把故事主线绑定到任何具体玩家角色或角色背景；不要假设固定玩家角色（PR）…」
  准备阶段聊天区的故事梗概直接展示了 `premise`，于是内部提示泄漏给玩家。
- 修复：
  - `StoryGeneratorService.generate` 不再把 `story_generation_guidance` 拼入 `premise`；
    该约束仍只通过 draft LLM 系统提示与分层阶段提示传递给模型；
  - `app/domain/story_briefing.py::prep_synopsis_text` 增加兜底清洗：
    对历史房间/旧数据中混入的 `STORY_GENERATION_GUIDANCE` 文案在展示前剔除；
  - 新增回归测试确认调查模式房间的 `run_sheet.premise` 与等待区梗概消息都不包含上述内部指令。

## 二、准备阶段聊天区与 KP(AI) 对话

- 后端 `GameService.kp_ooc_chat`：
  - 允许 AI 主持房间在 `room.status == "lobby"` 的准备阶段调用（之前仅 playing/paused）；
  - `build_public_snapshot` 增加 `room_status`，准备阶段只读公开快照包含房间状态与公开梗概；
  - 准备阶段的玩家提问与 KP(AI) 回复 payload 增加 `phase="prep_chat"`（双方消息均标注），
    仍为只读、无工具、不改状态、公开可见、经过秘密/内部字段守卫；
  - KP OOC 系统提示增加准备阶段说明：可介绍公开梗概/角色/流程，不推进剧情、不泄露隐藏设定；
  - `public_progress_summary` 在准备阶段补充公开故事梗概（mock/降级时也可回答）。
- 上下文隔离：
  - `kp_ooc_service.public_chat_history` 在 `room.status != "lobby"` 时过滤 `phase="prep_chat"`
    的公开桌聊记录；正式开始后的 KP OOC 历史不再包含准备阶段对话；
  - 主对局主持上下文本就以 `include_chat=False` 排除 room.chat；测试同时验证准备阶段问答
    不进入正式开局后的 public_snapshot / KP OOC history。
- 前端：
  - 旧版等待区聊天表单新增 `#waiting-chat-target`（仅 AI 主持房间显示：全体 / KP（AI）/ DM（AI）/ GM（AI）），
    选择 KP(AI) 时调用 `/api/v1/rooms/{id}/kp-chat`，并按 `ai_kp`/`target=kp` 着色；
  - React `RoomChat` 增加同样的对谁选择（`allowKp` + `masterLabel`），调用 `sendKpOocChat`，
    准备阶段聊天记录按 `payload.from/target` 添加 `chat-ai-kp` / `chat-target-kp` 样式；
  - 提问期间切换加载光标。

## 三、验证

- 新增/更新测试：
  - `tests/test_prep_synopsis_and_recommendation.py`：
    - 调查模式 premise 与准备区梗概不包含内部生成指令；历史数据展示前清洗；
    - 旧版/React 准备阶段聊天目标选择与 `/kp-chat` 接线断言；
  - `tests/test_kp_assist_quality.py`：
    - lobby 允许 KP(AI) 对话、双方消息标记 `phase=prep_chat`；
    - 开局后 KP OOC history / snapshot 不包含准备阶段问答。
- 全量测试：**1015 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 160 模块）。
- 前端：旧版与 React 构建通过。
- 真实模型平台 E2E：`data/golden/eval/platform_feature_map_e2e_20261222.json`（`passed=true`）：
  - `investigation_room_real`：
    - `synopsis_leak_absent=true`
    - `prep_synopsis_in_chat=true`
    - `prep_kp_chat_ok=true`
    - 真实模型回复示例：「目前公开的梗概是：故事名《湿钟》……现阶段仍在筹备……」
  - 功能图谱已更新：31/31 verified。
- 服务已重启：http://127.0.0.1:8904/、http://127.0.0.1:5192/。
