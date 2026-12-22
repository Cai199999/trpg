# 房间标题来源统一与准备门槛（2026-12-22）

## 一、KP 说明中的标题是什么，以及统一方案

- 准备阶段聊天区故事主持/故事 Agent 说明里的标题，来自故事生成器输出的 `run_sheet.title`
  （即故事 draft 模型/确定性兜底的标题），并不是单独的标题 Agent 结果。
- 结论：直接采用故事主持输出的标题是合理的，尤其可以避免三个标题来源不一致：
  - 用户填写标题；
  - 故事 draft 标题；
  - 异步标题 Agent 标题。
- 统一规则：
  - **用户填写标题时**：用户标题是唯一真源。
    - `StoryGeneratorService.generate_draft` 不再让 draft 模型润色覆盖显式传入的 `title`；
    - `RoomService._create_rows` 把 `story_data["title"]` 同步为用户标题；
    - 准备阶段聊天区说明使用用户标题。
  - **用户留空且为生成式故事**：
    - 房间初始标题直接采用故事主持 Agent 的 draft 标题（不再用“未命名故事”占位）；
    - 异步标题 Agent 仍按原设计后台运行，成功或失败回退时同步更新：
      - `room.title`
      - `run_sheet.title`
      - 已有 `room.chat` 中 `phase="prep_synopsis"` 消息的正文标题（`TitleAgentService._sync_prep_synopsis`）；
    - 因此界面标题、故事标题与准备阶段说明标题始终一致。
  - 预设故事仍直接使用模组标题。

## 二、角色未完善不允许准备，进入默认未准备

- `RoomService._create_rows`：房主进入房间时 `ready=False`（此前房主默认已准备）；
  加入房间的玩家本来即 `ready=False`；AI 成员仍按系统自动就绪处理。
- `RoomService.set_ready`：
  - 当 `ready=True` 且成员不是 GM 时，先检查该成员 `RoomCharacter` 是否完整；
  - 未创建角色或仍是待确认占位角色时返回 `409 CHARACTER_INCOMPLETE`：
    「角色尚未完善，请先完善角色后再准备」；
  - 完整后再执行原有角色组成校验 / 人类 KP 审批校验。
- `GameService.start`：
  - 仍严格校验所有玩家角色完成（含房主与 AI 占位）并校验其他玩家准备状态；
  - 房主点击“开始游戏”视为房主自己的准备确认（仅非 GM 主持房间），因此其他玩家准备后
    房主可直接开局；房主角色未完善仍会被 `CHARACTER_INCOMPLETE` 拦截。

## 三、验证

- 更新测试：
  - `tests/test_room_character_and_title.py`：
    - draft 标题作为初始房间标题、标题 Agent 完成后同步房间与准备区说明；
    - 用户标题覆盖 draft 标题且进入说明；
    - 进入默认未准备、角色未完善时准备被拒、完善后可准备。
  - `tests/test_multiplayer.py`：房主进入默认未准备，其他玩家准备后房主开始可正常开局。
  - `tests/test_p2_evolution.py`：准备阶段自动触发预生成（幂等）。
- 全量测试：**1016 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 160 模块）。
- 真实模型平台 E2E：`data/golden/eval/platform_feature_map_e2e_20261222.json`（`passed=true`）：
  - `investigation_room_real`：
    - `synopsis_title_matches_room_title=true`
    - `synopsis_leak_absent=true`
    - `prep_kp_chat_ok=true`
  - 功能图谱已更新：31/31 verified。
- 服务已重启：http://127.0.0.1:8904/、http://127.0.0.1:5192/。
