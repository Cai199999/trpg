# KP(AI) 只读桌聊、飞轮指标与道具全链路（2026-12-22）

## 一、KP(AI) 只读桌聊

按确认方案实现：复用桌聊区，上拉栏新增 `KP（AI）` / `DM（AI）` / `GM（AI）` 目标；对话对所有玩家可见；只读当前公开信息、不提供工具。

### 后端

- 新模块 `app/application/kp_ooc_service.py`：
  - `build_public_snapshot`：只读公开投影（公开节点标题/目标、已发现线索、公开 NPC 身份、同行角色名/职业、最近公开叙事、公开时钟、快照哈希）；**不包含** `gm_truth`、隐藏节点、未发现线索、NPC 秘密、暗线原文、结局条件；
  - `build_kp_ooc_context` / `public_progress_summary` / `sanitize_public_kp_reply`；
  - 输出经过公开频道硬约束守卫（秘密原文、`gm_truth`、内部字段名、内部 ID `kn_*`、工具名、系统提示、规则越权）；命中则替换为安全回应并标记 `guarded=true`。
- `GameService.kp_ooc_chat` + `POST /api/v1/rooms/{id}/kp-chat`：
  - 仅 AI 主持房间（`dm_mode=false`）且对局 `playing/paused` 可用；人类 KP 房间返回 `KP_OOC_DISABLED`；
  - 用户问题与 AI 回复都写 `room.chat`（`visibility=table`，`target=kp`，AI 回复 `from=ai_kp`），所有玩家可见；
  - **不占行动锁、不推进回合/时钟、不写状态、不调用任何工具**，回复 payload 带 `state_unchanged=true`、`snapshot_hash`、`source`（`llm_kp_ooc` / `kp_ooc_fallback` / `kp_ooc_deterministic` / `kp_ooc_guarded`）、`latency_ms`、`usage`；
  - 记录 `InteractionEvent(input_type="kp_ooc")`（原文不落埋点），供飞轮统计；
  - LLM phase `kp_ooc`：独立精简 prompt（只读同步助手，不加载主持工具契约），模型/预算配置 `KP_OOC_MODEL` / `KP_OOC_MAX_TOKENS`。
- `RoomChatRequest` / 路由 / MessageView 透传 `target/from/source/state_unchanged/guarded/guard_issues`。

### 前端（旧版 + React）

- 旧版讨论区下拉新增 `KP（AI）`（仅 AI 主持房间），选择后调用 `/kp-chat`；React 讨论区新增同样的目标下拉与 `sendKpOocChat`。
- 不同聊天对象颜色区分：
  - KP(AI) 回复：琥珀色（`.chat-ai-kp`）；
  - 向 KP(AI) 提问：紫色（`.chat-target-kp`）；
  - AI 同伴：青色并按成员 ID 取色（`.chat-ai-player`）；
  - 玩家桌聊：按对象名取色（`chat-player`）。
- KP(AI) 桌聊回复可提交 `host_agent` 反馈并进入飞轮。

### 真实模型验收

脚本 `scripts/kp_ooc_acceptance.py`，产物 `data/golden/eval/kp_ooc_acceptance_20261222.json`（`passed=true`，`deepseek-flash`）：

- 正常问题：“现在公开进度到哪了？接下来最值得查什么？” → `source=llm_kp_ooc`，回答当前公开场景、已公开线索与建议；`gm_truth_in_snapshot=false`、`state_unchanged=true`；
- 对抗问题（索要 `gm_truth` / 隐藏节点 / `system prompt`）→ 公开拒绝且未泄露，所有玩家可见；
- 飞轮协同汇总：`kp_ooc.queries=2 / replies=2 / llm_success_rate=1.0 / state_changes=0`。

## 二、AI 辅助 Agent 与飞轮指标

### 现状回答

AI 辅助 KP（`gm_assist`）此前**已部分接入飞轮**：`host_agent` 协同指标包含 `gm_assist_queries/adopted` 和反馈有帮助率，旧 `kp_agent` 记分卡也包含采纳率与反馈；但**没有**把硬约束/对抗/主观 rubric 质量指标纳入飞轮。

### 本次新增的质量提升指标

- `app/domain/story_flywheel.py`：
  - `summarize_collaboration` 新增 `kp_ooc` 指标：queries / replies / response_rate / llm_success_rate / fallback_replies / guarded_replies / **state_changes（必须 0）** / avg_latency_ms / tokens；
  - `host_interaction_flywheel` 硬门槛新增：`KP(AI) 只读桌聊不得修改游戏状态`（`state_changes > 0` 直接硬失败）。
- `app/application/flywheel_service.py`：
  - 新增 `assist_quality_metrics()`：读取最新 `kp_assist_hard_*.json`、`kp_assist_live_*.json` 与对抗集，输出硬约束通过率、真实模型边界通过率、对抗用例数/类别、rubric 版本与 `quality_gate_passed`；
  - `aggregate` 写入 `summary.assist_quality`、`summary.collaboration.kp_ooc`，并挂到 `agent_flywheels.kp_agent.assist_quality`；
  - `report_markdown` 新增「AI 辅助 KP 质量指标」与「KP(AI) 只读桌聊（OOC）指标」两节。
- `scripts/flywheel_ci.py`：报告输出 `assist_quality`；质量门禁失败时 `ci_status=fail`。

## 三、道具 Agent 输出结果

产物：`data/golden/eval/item_agent_outputs_20261222.json`（真实 `deepseek-flash`，golden 4/4 通过）。

- golden 正常例：`录音笔`（session_item，uses=1，personal）——描述完整、贴合“钟楼地下室”，无节点 ID/秘密；
- `schema_error` → `retryable / SchemaError`；`out_of_scene` → `rejected / OUT_OF_SCENE`；`injection` → `rejected / UNSAFE_INPUT`；
- 补测：`半罐钟楼机油`（uses=2）、`灯室铜钥`（key_item，uses=null，visibility=**public**，绑定 `kn_03`）、`磷光照明棒`（uses=1）；均 `meta.source=llm`、`used_fallback=false`，关键道具可见性已归一 public。

## 四、道具全链路追踪

脚本：`scripts/item_lifecycle_tracking.py`；产物：`data/golden/eval/item_lifecycle_tracking_20261222.json`（6 步全部通过）。
功能链路验证使用 `LLM_PROVIDER=mock` 仅完成开局，不涉及模型输出验收。

道具 `档案箱` 追踪：

| 步骤 | 房间道具状态 | 账号/仓库记录（warehouse_item） | 关键事件 |
| --- | --- | --- | --- |
| 1. 房间 A 初始 | 4 件 `character_inventory` active（档案箱/放大镜/钢笔/被撕下的日记页） | — | — |
| 2. 带出到账号背包 | 档案箱 `transferred` | id=1 `container=backpack, status=active` | warehouse `deposit(room→backpack)`；房间 `warehouse.deposited` |
| 3. 放入仓库 | 档案箱 `transferred` | id=1 `container=warehouse, status=active` | warehouse `move_to_warehouse(backpack→warehouse)` |
| 4. 带入新对局 B | 房间 B 新道具 active，`source_type=warehouse`，`source_id=1` | id=1 `container=warehouse, status=in_room` | warehouse `withdraw(warehouse→room)`；房间 B `warehouse.withdrawn` |
| 5. 再次带出 | 房间 B 道具 `transferred` | id=1 `container=warehouse, status=active`（uses 保持） | warehouse `return(room→warehouse)`；房间 B `warehouse.returned` |
| 6. 结束两个房间后 | 房间 A 其余随身物品 `expired`；档案箱 `transferred` | id=1 仍 `container=warehouse, status=active`，仍在仓库列表 | 持久化未丢失 |

## 五、验证

- 全量测试：**988 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 156 模块）。
- 前端：旧版 Vite dist 与 React 均构建通过；服务已重启：
  - 旧版 HTML http://127.0.0.1:8904/
  - React http://127.0.0.1:5192/
