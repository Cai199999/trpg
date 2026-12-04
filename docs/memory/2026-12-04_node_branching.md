# 2026-12-04 节点扩容与多结局分支

> 状态：已落地并验证；`pytest -q` **137 passed**，Mock E2E 三场景 6/6 完局。

## 1. 本次目标

先提升关键节点数量，再实现真正的多结局/节点分支，替换 `resolve_node` 固定取
`endings[0]` 的实现。

## 2. 节点扩容

- 生成式故事改为按时长缩放剧情图：
  - 30 分钟：3–5 个节点；
  - 45 分钟：10–12 个节点；
  - 60 分钟：12–15 个节点。
- 节点数由“时长区间 + 本局 seed”决定，同种子可复现，不同种子在区间内变化。
- 图结构：入口 → 若干“双线/单点”步骤 → 终局；双线在第 2 步起出现，
  行动关键词决定走调查线还是人物线，下一步汇合。单局只经过每条双线的一条。
- 三套手工预设仍为固定 6 个节点（铁门/抓痕/村口等主线 + 1 条支线）。
- 三套预设同步扩为 6 个节点：
  - 灯塔：铁门 → 日志/踪迹 → 控制台 → 海蚀洞 → 最后的灯；
  - CoC：抓痕 → 钟室影子/地下墓室 → 第十三声 → 钟腹 → 最后的钟声；
  - DnD：村口 → 矿坑/灰石档案 → 灰石祭坛 → 守誓者的低语 → 誓约的抉择。
- 每个预设新增 4–5 个结局，按玩家最终行动进入不同结局。

## 3. 分支与结局引擎

新增 `app/domain/story_graph.py`：

- 条件表达式：`<node>_resolved`、`resolved:<node>`、`failed:<node>`、
  `outcome:success/failure`、`clue:<id>`、`clues>=N`、`flag:<name>`。
- 复合条件：`{"all": [...]}` / `{"any": [...]}` / `{"not": ...}`。
- `select_next_link`：关键词 > 特定条件 > 默认链接。
- `select_ending`：行动关键词优先，其次线索数/剧情标记/节点成败，
  最后回退 `default: true` 或最后一个结局。
- `record_resolution`：写入 `node_outcomes`、`failed_nodes`、`flags`。

`resolve_node` 现在：

- 优先使用本回合真实检定四态（`GameContext.check_states`），而不是 LLM 的 `pending`；
- 支持 `choice` 参数与行动原文一起做关键词匹配；
- 结局写入 `state.ending_id / ending_epilogue / ending_outcome`，
  并追加 `ending.reached` 事件用于赛后归档与统计。

## 4. 关键文件

```text
app/domain/story_graph.py                    条件/分支/结局引擎
app/tools/registry.py                        GameContext 增加 action/check_states；resolve_node 接入剧情图
app/application/game_service.py              传递行动原文；combat 节点允许战斗推进
app/application/story_generator_service.py   按时长生成 3–15 节点、双线分支、4–6 个结局、全节点 Mock
app/application/eval_service.py              E2E 场景扩到 6 回合
app/content/packs/*/modules/*.json           三套预设 6 节点与多结局
app/content/packs/*/mock/*.json              新节点与结局的确定性 Mock
app/content/lighthouse_30.json               旧 demo run sheet 同步（保留 d100_core@0.1.0 绑定）
tests/test_story_graph.py                    条件、分支、结局单元测试
```

## 5. 验证

```bash
pytest -q
black --check app tests migrations scripts
node --check app/static/app.js
python scripts/eval_e2e.py --mock
```

- 全量：**137 passed**
- Mock E2E：三场景 × 6 回合，100% 完局，0 泄露、0 fallback、0 工具失败。
- 人工分支验证（Mock）：
  - 灯塔后门支线 → `ending_escape`；
  - CoC 回应钟声 → `ending_bell`；
  - DnD 续下誓约 → `ending_oath_kept`。

## 6. 追加：标签、角色来源与 AI 座位

- 大厅标签筛选：
  - 修复展开后高度/宽度裁切问题，标签尺寸在收起/展开时保持一致；
  - 按本机点击次数排序，常点标签自动提前，其余收进“展开标签（N）”；
  - 点击计数存 localStorage（`trpg.tagClicks.v1.<profile_id>`），服务端持久化后置。
- 角色来源：
  - `character` 新增 `origin` 与 `tags_json`（迁移 `0007_character_origin`）；
  - 来源：`lobby` / `room` / `retained`；
  - “不允许自带卡”只禁止角色库外部角色，预制卡与房间内新建（`inline` / `origin=room`）仍允许。
- 赛后保留：
  - `POST /rooms/{id}/retain-character`；
  - 有角色库来源时原地升级为 `retained`，预制卡则静默新建一张完全相同的保留角色；
  - 保留角色调用角色 Agent 返回 `CHARACTER_RETAINED_LOCKED`。
- 角色幂等：比较规则、名字、完整角色卡、`origin` 与 `tags_json`；标签不同不合并。
- 角色列表：每项返回 `last_adventure`（最近房间、标题、状态、时间），前端右侧展示。
- AI 座位：
  - `POST /rooms/{id}/ai-members`、`DELETE /rooms/{id}/ai-members/{member_id}`；
  - 仅房主、仅准备阶段；AI 自动准备，占用座位并生成角色快照与地图 token；
  - 行动 Agent 暂未接入。
- 等待区角色创建：
  - 故事 Agent 生成故事时输出 `character_requirements`：`minimums`（全员硬下限）、
    `recommended`（推荐值）、`party`（如至少 N 人某属性 ≥ N）与 `notes`；
  - `GET /rooms/{id}/character-form`：读取故事/状态要求，返回空白基础卡与点数池；
  - `POST /rooms/{id}/characters`：唯一保存入口，校验最低值/上限/点数池，
    不要求点数用完；
  - 面板只保留基本信息、属性与背景；头像支持预设、导入；
  - 新增可选 `secret_line`（暗线）：仅玩家、角色 Agent 与 GM 知道，公开叙事护栏拦截原文；
  - 头像生成是角色 Agent 的 `generate_avatar` 工具，当前用确定性 SVG，真实生图后置；
  - 角色 Agent 传入 `room_id` 后读取本局要求，返回 `warnings` 与剩余点数；
  - 主 Agent 可通过 `room.state_json.character_requirements` 覆盖最低值、
    推荐值、队伍条件与点数池；
  - 大厅 `/me/characters/form` 同时返回 `base_sheet` 与 `requirements`：
    只使用规则集最低值，不读取故事要求；预设字段（年龄、幸运、默认物品等）全部清空。

## 7. 按顺序补齐基线差距（1–5）

1. 基线 v1.1：`BASELINE_v1_1.md`、`golden_set_v1_1.md`，v1.0 标记为历史。
2. 真实登录：`auth_service` + `/auth/register|login|me`；Bearer token；
   请求级 `current_user_id` 让现有仓库/服务自动切到真实账号；前端个人中心可登录/注册/退出。
3. 次要节点：`ask_player` 工具；`question.asked` 对当前玩家可见；
   `POST /rooms/{id}/answers` 落隐藏 `question.answered`；AI 上下文新增 decisions。
4. 失败代价：节点 `failure_effects` 扣 HP/SAN/时钟；生成式故事默认失败扣资源。
   NPC 增加 `goal/attitude` 并进入 GM 上下文。
5. 队伍条件：开局计算 `party` 要求，未满足只发 `party.warning`，不阻塞。

剩余：MySQL/并发/LLM 队列、AI 玩家行动 Agent、真实生图、笔记本/标签服务端同步。

## 8. 已知限制

- 三套手工预设仍为固定 6 节点，不随时长缩放。
- 分支关键词是规则启发式，复杂表述仍可能选到默认线。
- 真实 LLM 评测需等 DeepSeek 余额恢复后重跑。

## 9. GM 频道层与暗线线程

- 每玩家独立 `gm:<profile_id>` 频道，visibility 仅对该玩家。
- AI 工具：`send_gm_message`、`open_secret_thread`、`send_gm_note`。
- 真人 GM：`POST /rooms/{id}/gm-messages`、`GET /rooms/{id}/gm-channels`。
- 玩家同意公开：`POST /rooms/{id}/share-secret`。
- 主 GM 上下文只注入当前行动玩家的 GM 频道；其他玩家密语不进入。
- 暗线线程 P0：
  - 主 GM 调 `open_secret_thread` 立即返回，公开回合不等待；
  - 暗线 Agent 在 GM 频道多轮沟通，建议默认选择由暗线 Agent 给出；
  - 主线推进到/越过 `deadline_node_id` 或终局时，未决定则采用默认；
  - 主 GM 只收到 `public_safe_summary + effects + constraints`；
  - 线程迁独立表 `secret_thread`（迁移 `0008`）；
  - 任务进 `agent_job` 持久 outbox（迁移 `0009`）；应用内 worker 或
    `python scripts/agent_worker.py` 独立运行；
  - 首聊与回复均可由独立 LLM 上下文生成（暗线 + 摘要 + 私聊历史）；
  - 失败重试 3 次；多 worker 前仍需任务级幂等/抢占锁与死信处理。
- Agent 调试：`GET /rooms/{id}/agent-trace`（工具调用、降级、决策、节点、暗线线程）。
