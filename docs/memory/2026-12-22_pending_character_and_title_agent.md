# 待添加角色占位与异步故事标题 Agent（2026-12-22）

## 一、添加 AI 玩家不再出现未知新角色

### 问题与规则

- 之前添加 AI 玩家时在角色池用尽等情况下可能出现房主没见过的占位/默认角色；
- 现在：
  - 添加 AI 玩家优先从当前故事角色池（未占用的预设角色）中选一个；
  - 角色池没有其他可用角色时，创建 **加号待添加角色**（`_pending_character=true`、空姓名/职业，不分配任何真实角色）；
  - 人类玩家未创建/未选择角色也视为待完善角色；
  - **开始游戏时校验所有玩家角色完整性**（AI 待添加占位 + 人类未创建角色），存在未完善角色时拒绝开局，返回 `CHARACTER_INCOMPLETE` 与提示 `请完善角色：...`（列明 AI 同伴席位/玩家名）；
  - 房主在等待区给对应角色补全后（AI 换预设角色/人类选角或创建），即可正常开局。

### 实现

- 领域模块 `app/domain/character_readiness.py`：
  - `pending_placeholder_sheet()`：`{"_pending_character": True, "name": "", "occupation": "", "avatar": None}`；
  - `is_pending_character_sheet` / `is_character_incomplete`。
- `app/application/room_service.py`：
  - `_ai_pregen_sheet(..., allow_placeholder=True)`：无可用预设且未显式指定时返回占位角色，不再报错或误用未知角色；
  - 场景 token 名使用 `待添加角色`；
  - `_member_views` 增加 `pending_character` / `pending_character_label`。
- `app/application/game_service.py`：
  - `start` 在准备/审批校验前统一检查所有非 GM 玩家角色完整性，未完善直接抛 `CHARACTER_INCOMPLETE`；
- 前端：
  - 旧版/React 等待区成员显示加号头像与「待添加角色/未创建角色」「待完善角色」标记；
  - 开始按钮不再静默禁用，点击后由后端返回具体原因并展示提示（旧版同时 toast）；
  - React 添加 AI 玩家不再强制传 `pregens[0]`，交给后端选择未占用预设或占位角色。

## 二、房间标题生成与异步命名 Agent

### 现状（修改前）

- 用户填写标题 → 直接使用；
- 预设故事 → 使用模组标题；
- 生成式故事未填写标题 → 由故事生成 draft 的 LLM/确定性生成器同步生成 `title`（`generate_draft` → `_draft_with_llm`），开局 finalize 继续沿用 `run_sheet.title`。没有独立起名 Agent。

### 新实现

- 新增 `app/application/title_agent_service.py`：
  - 仅在「生成式故事 + 用户未填标题 + 真实模型可用」时启用；
  - 创建房间先返回占位标题 `未命名故事`（`title_status=pending, title_source=title_agent, title_fallback=<draft 标题>`），房主立即进入等待区；
  - 后台线程 `TitleAgentService.schedule(room_id)`：
    - 从故事 Agent 公开大纲 `build_story_outline`（premise / opening / beats / 节点概述 / NPC 名称职业 / 标签 / 冒险设想 / 筹备稿）构造上下文，不读取 gm_truth/秘密；
    - 调用命名模型（`TITLE_AGENT_MODEL`，空则回退 `STORY_DRAFT_MODEL`/`DEEPSEEK_MODEL`，`TITLE_AGENT_MAX_TOKENS=512`），只输出 `{"title":"..."}`；
    - 校验标题：2–24 字、去书名号/引号、拒绝序号式命名（第X个/夜/声等）、失败重试一次；
    - 成功后更新 `room.title` 与 `run_sheet.title`，写 `room.title.generated` 事件，`title_status=generated`；
    - 失败时显式记 `title_status=failed` / `title_error`，回退到 draft 标题并写 `room.title.failed`，不伪装成功；
  - `TitleAgentService.wait/status` 供观测与验收；mock 环境不启动后台线程，直接沿用 draft 确定性标题。
- 保护标题不被覆盖：`_finalize_generated_story` 与故事蓝图 materialize 不再覆盖 `title_source in {title_agent, title_agent_fallback}` 的房间标题，并在最终状态复制 `title_source/title_status/title_fallback/title_error` 等字段。
- 前端房间标题在 `title_status=pending` 时显示「（生成标题中…）」，轮询刷新后自动变为生成的标题。
- 配置：`TITLE_AGENT_LLM_ENABLED` / `TITLE_AGENT_MODEL` / `TITLE_AGENT_MAX_TOKENS` / `TITLE_AGENT_TIMEOUT_SECONDS`。

### 真实模型验收

脚本 `scripts/title_agent_acceptance.py`，产物 `data/golden/eval/title_agent_acceptance_20261222.json`（`passed=true`，`deepseek-flash`）：

- 未填标题创建：立即返回 `title=未命名故事 / title_status=pending / title_source=title_agent`；
- 后台命名完成：`title=雾中灯塔播旧船名`、`title_status=generated`、`title_agent_model=deepseek-flash`，`run_sheet.title` 同步更新；
- 用户填写标题：`我的测试标题 / title_status=fixed / title_source=user`，不调度命名 Agent。

## 三、验证

- 新增测试 `tests/test_room_character_and_title.py`（5 条：占位角色/补全开局、人类未创建角色拒绝、标题校验与重试、异步标题调度与保护、前端标记）。
- 全量测试：**993 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 158 模块）。
- 旧版 Vite dist 与 React 已重新构建，服务已重启：
  - 旧版 HTML http://127.0.0.1:8904/
  - React http://127.0.0.1:5192/
