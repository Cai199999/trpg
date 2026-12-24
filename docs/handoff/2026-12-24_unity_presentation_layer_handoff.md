# trpg-agent → 表现层（Unity 3D）交接文档

> 日期：2026-12-24  
> 输出方：trpg-agent（平台侧 / AI 规则与对局服务端）  
> 接收方：表现层 CC（Unity 2022.3.62f1 项目，独立目录）  
> 依据：本仓库当前代码（`app/`、`web/`、`docs/spec/`）实际实现，而不是仅按设计草案  
> 边界：本文档只描述平台对外契约；表现层项目与平台是两个独立目录，双方只通过 HTTP / WebSocket 对接，互不写对方文件。

---

## 一、平台自述：trpg-agent 是什么

### 1.1 一句话

trpg-agent 是一个**房间制 AI 跑团平台**：服务端负责规则、骰子、检定、战斗、故事节点、AI GM 叙事、角色/道具/背包与全部状态变更；前端只负责渲染服务端已经确定的结果。

### 1.2 技术形态（回答“平台是什么”）

- **平台服务端是 Python / FastAPI**，不是 Java，也不是另一个 Unity 项目。
- 当前仓库有两套网页前端：
  - `app/static/`：原生 HTML/JS/CSS 旧版前端（**当前 `.env` 配置为 `FRONTEND_MODE=legacy`，实际在用**）；
  - `web/`：React 19 + Vite 新前端（已构建产出，可通过 `FRONTEND_MODE=react` 切换）。
- 三种规则模式彼此隔离：
  - `coc`：CoC 7e（d100 roll-under、理智、对抗、最小战斗）
  - `dnd`：D&D 5e SRD（d20、AC/HP、优势劣势、法术位）
  - `custom`：自定义 d100（v1/v2）
- 本地运行方式（`README.md`、`scripts/dev_up.py`）：
  - **Portal 统一入口**：`http://127.0.0.1:8900`
  - 三个模式服务：`8901`（coc）/ `8902`（dnd）/ `8903`（custom），各自独立进程、独立库
  - 启动：`python scripts/dev_up.py`（真实模型）或 `python scripts/dev_up.py --mock`（仅链路测试用 mock 模型）
  - 当前默认配置 `LLM_PROVIDER=openai_compatible`，走真实模型；mock 不得作为验收结果。
- 存储：开发默认 SQLite（`data/trpg_*.db`、`data/portal.db`），也可接共享 MySQL（`trpg_portal` / `trpg_coc` / `trpg_dnd` / `trpg_custom`，见 `~/Workspace/RESOURCES.md`）。

> 端口现状提醒：`8900–8903` 已登记给 trpg-agent。截至 2026-12-24 探测，这四个端口当前**未在监听**；需要联调时由平台侧/用户按需启动。表现层如需自用端口，先在 `~/Workspace/RESOURCES.md` 登记，并避开 `8900–8903` 及已登记端口。

### 1.3 核心架构原则（表现层必须遵守）

1. **服务端是唯一事实来源**：骰子点数、检定成败、移动结果、战斗结算、节点推进全部由服务端决定并落事件日志。客户端**不掷骰、不判定、不自行改状态**。
2. **事件日志只追加**：房间内所有变化按 `seq` 递增记录，支持重连按 `last_seq` 回放。
3. **可见性在服务端裁剪**：玩家只能收到 `channel != dm` 且 `visibility` 为 `table` / `public` / `player:<自己的profile_id>` / 自己所在分头场景的事件。暗骰、DM 频道、秘密不会进入玩家事件流。
4. **动画幂等**：同一 `seq` 只播放一次；断线重连按快照重建场景，不依赖动画历史。

### 1.4 平台侧现有 3D 现状（供参考，不是 Unity 实现）

- `docs/spec/23_immersive_frontend_3d.md` 明确了平台自身的 3D 演进口径：
  - 网页端 3D 首选 **Three.js**（渐进增强，WebGL 失败回退 2D），不为此迁移前端框架；
  - 已有落地：**零依赖 CSS 3D 场景切片**（区域是 DOM 节点、token 用头像与文字、无 WebGL 依赖）和 SVG/CSS 骰子动画；
  - 仍未实现：真实模型、纹理、光照、粒子、过场、语音。
- 也就是说：**平台仓库里没有 Three.js/WebGL 渲染器，也没有任何 Unity 资产或 Unity 工程**。Unity 表现层是新增的独立客户端，直接消费平台 HTTP/WS 契约即可。

### 1.5 对表现层只读参考的文件（都在本仓库，**只读，不要修改**）

| 路径 | 用途 |
| --- | --- |
| `app/api/routes.py` | 全部 HTTP 路由与请求体 |
| `app/api/ws.py` | WebSocket 推送实现 |
| `app/portal.py` | Portal 反代、`X-Mode`、WS 代理、登录/demo |
| `app/domain/views.py` | `SessionView` / `MapView` / `Token` / `Message` 数据结构 |
| `app/infrastructure/db/repository.py` | `build_view()`、事件信封与可见性过滤、消息列表 |
| `app/tools/registry.py` | `dice.rolled`、`check.resolved`、`map.token_moved`、`combat.*` 等事件的真实 payload |
| `app/application/check_service.py`、`app/rulesets/coc7e/ruleset.py` | 检定结果字段 |
| `app/domain/combat.py` | `combat_summary` 字段 |
| `docs/spec/06_event_schema.md` | 事件类型设计（含尚未实现的规划项） |
| `docs/spec/07_room_api.md` | 房间 API 设计 |
| `docs/spec/19_map_formats.md` | zone / grid 地图格式 |
| `docs/spec/23_immersive_frontend_3d.md` | 平台 3D 表现层边界与验收断言 |

> 注意：`docs/spec/06`、`07` 是早期设计稿，部分字段与当前代码有差异。**以本文档给出的当前实现口径与代码为准**。

---

## 二、逐条回答表现层 CC 的问题

### 0. 关于环境前提（Unity 许可证 / WebGL / Blender / dotnet）

- 这些属于表现层本机环境，平台侧无法代劳：
  - Unity 许可证（`Unity_lic.ulf`）需在 Unity Hub 登录并激活，否则 batch mode 编译/构建可能无法启动；
  - 缺少 WebGL Build Support 模块，当前无法出 WebGL 包。
- 平台侧建议：**MVP 用 Linux Standalone 桌面构建即可绕开 WebGL 和许可证之外的问题**；如果最终要嵌网页，见第 2 节两种路线与额外约束。
- Blender 4.2 / dotnet 可用，足够做程序化占位模型与工具链，不影响协议对接。

---

### 1. 目标游戏平台的对接方式（最关键）

#### 1.1 平台是什么、接口在哪里

- **平台 = Python FastAPI 服务端 + HTTP + WebSocket**。没有现成 Unity SDK，也不需要嵌进平台代码；Unity 作为独立 HTTP/WS 客户端直连即可。
- 两个接入点：
  1. **经 Portal（8900）**：统一账号入口，HTTP 需带 `X-Mode: coc|dnd|custom`，WS 需带 `?mode=coc|dnd|custom`。
  2. **直连某个模式服务（8901/8902/8903）**：该进程已固定模式，不需要 `X-Mode` / `mode`。
- 健康检查：`GET /health`（Portal 返回 `{status, service:"portal", modes}`；模式服务返回 `{"status":"ok"}`）。
- 接口代码位置就在本仓库 `app/api/routes.py`（只读参考）。

#### 1.2 鉴权方式

**HTTP**

- 注册：`POST /api/v1/auth/register`，body `{email, password(≥8位), display_name?}` → 返回 `{token, user, profiles}`（经 Portal 时 `profiles` 会合并三个模式）。
- 登录：`POST /api/v1/auth/login`，body `{email, password}` → 返回 `{token, user, profiles}`。
- 本地演示账号（Portal）：`POST /api/v1/auth/demo` → 返回 `{token, user, profiles}`。
- 之后所有 HTTP 请求带：`Authorization: Bearer <token>`。
- 模式服务本地开发保留 **demo 兼容**：不带 token 也能访问（会落到 demo 账号）。**联调/验收请务必带 token 并显式传 `profile_id`**，避免多个房间/档案串数据。
- 当前登录返回 `profiles` 每项字段：`{id, slot, family, display_name}`（经 Portal 还会附带 `mode`）。房间相关接口通过 `profile_id` 查询参数指定当前档案；部分接口支持 `X-Profile-Id` 请求头（Portal 会透传 `Authorization`、`Content-Type`、`Accept`、`X-Profile-Id`）。

**WebSocket**

- 经 Portal：`ws://127.0.0.1:8900/ws/rooms/{room_id}?mode=coc&token=<token>&profile_id=<id>&last_seq=<n>`
- 直连模式服务：`ws://127.0.0.1:8901/ws/rooms/{room_id}?token=<token>&profile_id=<id>&last_seq=<n>`
- token 无效会先收到 `{"type":"error","code":"AUTH_INVALID","message":"登录已失效，请重新登录"}` 并断开；其他业务错误如 `{"type":"error","code":"ROOM_NOT_FOUND",...}` 后断开。
- 注意：**没有 CORS 中间件**。桌面客户端 / 非浏览器 HTTP 客户端没有影响；如果做成浏览器里的 WebGL 且与后端不同源，会被浏览器 CORS 拦截，需要平台侧另行加 CORS（见第 2 节）。

**错误格式**

- HTTP 统一：`{"error": {"code": "...", "message": "..."}}`（例如 `ROOM_NOT_FOUND` 404、`NOT_MEMBER` 403、`AUTH_INVALID` 401、`ROOM_STATE_INVALID` 409）。
- WS 错误：`{"type": "error", "code": "...", "message": "..."}`。

#### 1.3 状态推送通道与时序

- **主通道：WebSocket `/ws/rooms/{room_id}`**
  - 连接后，服务端从 `last_seq`（缺省 `0`）之后补发玩家可见事件，然后持续推送新事件。
  - 当前实现是**服务端每秒轮询数据库**再推送（`app/api/ws.py`），不是进程内即时事件总线：事件会有最多约 1 秒延迟，且**没有 `narrative.delta` 增量推送**；叙事正文以 `narrative.completed` 事件一次到达。
  - 服务端推送的每条消息信封（`app/infrastructure/db/repository.py::_event_dict`）：
    ```json
    {
      "kind": "event",
      "seq": 123,
      "type": "check.resolved",
      "channel": "table",
      "visibility": "table",
      "author_type": "system",
      "canon": true,
      "ruleset_id": "coc7e",
      "ruleset_version": "1.0",
      "created_at": "2026-12-24T10:00:00+00:00",
      "payload": { }
    }
    ```
    与早期 `06_event_schema.md` 的差异：**当前 WS 事件不含 `event_id` / `room_id` / `scene_id` / `node_id` / `scope_type` / `author_id` / `client_message_id`**，排序与去重只用 `seq`。
  - 客户端应实现：断线后带 `last_seq = 已处理的最大 seq` 重连；对重复 `seq` 幂等；重连后同时拉一次房间快照做状态校准。
- **HTTP 轮询兜底**
  - `GET /api/v1/rooms/{room_id}?profile_id=<id>`：返回完整 `SessionView` 快照（地图、token、角色、消息、战斗、回合等）。
  - `GET /api/v1/rooms/{room_id}/events?after_seq=<n>&profile_id=<id>`：返回可见事件数组。
  - `POST /api/v1/rooms/{room_id}/reconnect?profile_id=`：body `{"profile_id": <id>}` → 返回 `{view, last_seq}`。
- **行动流式输出（可选）**
  - `POST /api/v1/rooms/{room_id}/actions/stream?profile_id=<id>` 返回 SSE：
    - `event: delta` / `data: {"text": "..."}`（叙事增量）
    - `event: done` / `data: {"view": {...SessionView...}}`
    - `event: error` / `data: {"error": {"code","message"}}`
  - 非流式版本：`POST /api/v1/rooms/{room_id}/actions?profile_id=<id>` 直接返回最终 `SessionView`。
  - 如果 Unity 只做表现层，**建议 MVP 不自建行动输入**，或先只做简单文本输入框走 `actions`；流式叙事可后接。

#### 1.4 状态数据结构

`GET /room` 返回 `SessionView`（`app/domain/views.py`），核心字段：

```jsonc
{
  "session_id": 12,
  "title": "……",
  "status": "lobby | voting | starting | playing | wrapping | ended | closed | paused | cancelled",
  "clock_min": 15,
  "target_min": 45,
  "character": {
    "name": "……", "hp": 12, "max_hp": 14, "sanity": 55, "max_sanity": 65,
    "attributes": { }, "skills": { }, "inventory": [ ], "story": "……", "avatar": "..."
  },
  "map": {
    "mode": "zone | grid",
    "grid": { "width": 12, "height": 9, "cell_ft": 5 },   // grid 模式
    "zones": [
      {
        "id": "gate", "name": "堡门", "kind": "town", "visible": true,
        "space": { "x": -0.5, "z": 5.4, "width": 3.2, "depth": 2.2, "height": 1.2, "elevation": -0.5 }
      }
    ],
    "tokens": [
      {
        "id": "player_7", "name": "侦查员", "position": "gate", "visible": true,
        "x": null, "y": null, "kind": "player | npc", "avatar_url": "..."
      }
    ],
    "scene_id": null,          // 分头场景存在时为场景 ID
    "scene_name": null,
    "space": { "theme": "manor", "width": 14, "depth": 14 }  // 场景全局布局（来自内容包）
  },
  "messages": [
    { "id": 101, "role": "KP / DM", "kind": "narration | player | dice | chat | system",
      "text": "……", "created_at": "ISO 时间", "payload": { } }
  ],
  "state": {
    "play_mode": "……",
    "world_clock_min": 0,
    "combat": { /* 仅战斗中/存在战斗数据时，见下 */ },
    "turn_order": [1, 2], "turn_index": 0, "turn_member_id": 1,
    "turn_member_name": "……", "turn_started_at": 1735000000.0,
    "solo_positions": { "7": "zone_id" },
    "scene_membership": { "7": "scene_id" },
    "ending": null,
    "…": "其他故事/线索/内部状态；表现层不要依赖未列出的内部字段"
  },
  "members": [ { "member_id": 1, "profile_id": 7, "display_name": "……", "role": "host|player|gm", "is_ai": false, "seat_no": 1, "character_name": "……", "character_avatar": "..." } ],
  "current_member_id": 1,
  "last_seq": 123,
  "dm_mode": false,
  "ruleset": { "id": "coc7e", "version": "1.0", "name": "……", "engine_key": "coc7e" },
  "self_status": { "hp": 12, "max_hp": 14, "conditions": [ ], "lifecycle_status": "", "first_aid_used": false },
  "question": null,
  "secret_thread": null,
  "narration_nouns": [ ]
}
```

地图要点（`docs/spec/19_map_formats.md` + 当前实现）：

- **zone 模式（CoC / 自定义）**：`zones[]` 是区域，`tokens[].position` 是区域 `id`；玩家 token 按房间成员生成（`player_<profile_id>`），同队成员默认共享同一 `position`；单独行动者可能显示在独立场景地图（`map.scene_id/scene_name` 非空），并且主地图会隐藏该玩家。
- **grid 模式（DnD）**：`map.grid = {width, height, cell_ft}`，`tokens[]` 用 `x/y` 网格坐标；当前服务端战斗并不是网格战术战斗，移动仍以剧情/工具为主，不要假设有逐格寻路、距离、掩体、墙体、光照。
- **`space` 字段**：部分内容包（如 `the_sleepless_castle`）给 `map.space` 和 `zone.space` 提供了摆位与尺寸（`x/z/width/depth/height/elevation`、`theme/width/depth`）；缺失时前端自行环形布局。这些字段是为表现层准备的可选提示，**不是规则数据**。
- **迷雾**：服务端按玩家单独计算 `visible`（公共 reveal + 该玩家走过区域 + 分头场景可见区域）。当前只有**区域级迷雾**，没有格子级视野、墙体、光照。
- ⚠️ **隐私边界重要提醒（当前实现）**：`SessionView.map.zones` 会把 `visible=false` 的区域**连同真实 `id` 和 `name` 一起下发**，只是 `visible=false`；`GET /rooms/{room_id}/zones/{zone_id}` 对不可见区域虽然详情返回“这里仍被迷雾笼罩”，但仍返回真实 `name`。现有旧前端靠“不把真实 zone_id/name 写入 DOM、只显示‘迷雾’”来守住边界。**Unity 表现层也必须这样做**：不可见区域只渲染无信息占位（例如统一迷雾块/雾气），不得显示名称、不得用真实区域名去拼资产路径或写日志。若希望服务端直接脱敏，需要另立需求改平台（见文末待办）。

战斗数据结构（`app/domain/combat.py::combat_summary`，在 `state.combat` 中，也出现在 `combat.*` 事件里）：

```jsonc
{
  "id": "combat:12:ab12cd",
  "active": true,
  "round": 2,
  "current_id": "pc:1",
  "current_name": "侦查员",
  "order": ["pc:1", "foe:ghoul"],
  "combatants": [
    {
      "id": "pc:1", "name": "侦查员", "side": "party", "kind": "pc",
      "hp": 9, "max_hp": 14, "conditions": ["major_wound"],
      "defeated": false, "defeated_reason": "", "defending": false
    }
  ],
  "outcome": "", "ended_reason": ""
}
```

#### 1.5 关键事件类型与 payload（当前实际会推送的玩家可见事件）

完整类型很多（道具、线索、叙事、系统消息等），3D 表现层优先消费下列事件：

| `type` | 频道/可见性 | payload 主要字段 | 表现层用途 |
| --- | --- | --- | --- |
| `session.started` | table | `{title}` | 开局 |
| `action.declared` | table | 玩家行动文本（`text`、作者等） | 聊天/行动气泡 |
| `room.chat` | table/`player:<id>` | `{text, author_name, ...}` | 聊天 |
| `dice.rolled` | system/当前可见性 | `{expr, rolls: [..], modifier, total}` | 3D 骰子动画（**停在后端给定点数**） |
| `check.resolved` | table | `kind, skill, roll, target, degree, success, state(大失败/失败/成功/大成功), detail, candidates, difficulty, bonus_dice, penalty_dice, luck_spend, pushable, check_id, turn_id, actor_member_id, actor:{name}, effects?, ...`；理智检定另有 `loss/temporary_insanity`；DnD 字段以实际 payload 为准 | 骰子 + 成功/失败表现 |
| `check.hidden` | **dm 频道，玩家收不到** | 暗骰结果 | 不应出现在玩家表现层 |
| `map.token_moved` | table | `{token_id, requested_token_id, from, to}`（zone id） | token 移动动画 + 区域揭示（下一次快照里对应 zone `visible` 会变 true） |
| `combat.started` | table | `{reason, ...combat_summary}` | 进入战斗 UI / 先攻条 |
| `combat.attack` | table | 攻击方/目标、命中、伤害、`target_hp_before/after`、`target_conditions`、`combat_round` 等 | 攻击特效、血条变化 |
| `combat.turn` | table | `{kind:"combat_turn", actor:{id,name}, defend, defending, description, round, turn_id}` | 当前行动者提示 |
| `combat.ended` | table | `{outcome, ended_reason, round, combatants}` | 结束战斗表现 |
| `narrative.completed` | table | `{text, ...}`（GM 叙事正文） | 字幕/旁白面板 |
| `state.changed` | table/system | `{field, before, after, reason, ...}`（如 hp/sanity） | 状态刷新 |
| `ending.reached` | table | 结局信息 | 结算演出 |

说明：

- **`scene.activated`、`map.token_added`、`map.zone_revealed`、`map.fog_updated`、`combat.damage` 等只是 `06_event_schema.md` 里的旧设计名，当前代码不会推送**（场景/区域变化主要体现为 `map.token_moved` + 快照中 `visible`/`scene_id` 变化）。不要按旧表写死解析。
- `node.resolved` / `map.solo_position` / `check.hidden` 等是 `dm` 频道事件，玩家事件流拿不到。
- `messages[].id` 是**数据库事件主键**，不是 `seq`；动画去重/重放请用 WS 事件的 `seq`。
- 不要依赖 `state` 里的内部键（`pending_*`、`replan_*`、`secret_threads` 等）；平台会随时裁剪/变更。稳定可用的只有本文档列出的公开字段。
- 同一事件可能既在 WS 推送、又在 `messages` 里出现，且 WS 重连会补发：表现层需按 `seq` 幂等，避免重复播骰子/重复移动。

#### 1.6 3D 层要不要反向发命令回平台？

**默认：不要直接写状态，也不要在客户端自行实现“掷骰/移动/选目标”。**

- 当前玩家侧唯一合法的“行动入口”是文本行动：
  - `POST /api/v1/rooms/{room_id}/actions?profile_id=<id>`
    ```json
    { "text": "我走向门厅，检查门后的动静", "input_type": "free_text" }
    ```
  - 服务端交给 AI GM 规划并调用工具（`move_token`、`roll_dice`、`check`、`combat_*` 等），工具执行后状态落库、事件推送，再返回新的 `SessionView`。
  - 可选字段：`visibility: "table" | "solo"`、`scene_id`、`choice`、`input_type` 等（见 `ActionRequest`）。
- 当前代码中**不存在**面向玩家的“直接移动 token / 选目标 / 掷骰”REST 接口：
  - `docs/spec/07_room_api.md` 第 8 节写的 `POST /rooms/{id}/scenes/{scene_id}/tokens/{token_id}/move` 等**未在 `app/api/routes.py` 实现**；实际只有 `GET /rooms/{id}/scenes` 与 `POST /rooms/{id}/scenes/{scene_id}/join`。
  - 移动、掷骰、攻击都是 AI GM 的服务端工具（`app/tools/registry.py`）。
- 因此对 Unity 的建议：
  - **MVP（只读表现层 / 观演客户端）**：连接房间、拉快照、消费 WS 事件、渲染。玩家行动继续用平台现有网页输入，或 Unity 仅提供一个文本框调 `actions`。
  - **想要“点击目标/点击格子发出移动或攻击意图”**：需要平台侧新增受权限约束的意图接口（由服务端鉴权、校验距离/回合/迷雾后交给规则层），不能由 Unity 直接改地块或 token。这属于新增协议，需用户确认后再做。
- 例外：本地演示/自测可调用接口或写 fixture，但按项目规则 **mock/fixture 只用于打通链路，不得作为验收结果**；验收必须是真实模型 + 真实房间。

#### 1.7 推荐的最小联调流程（不用在 Unity 里重做大厅/筹备）

最省事的方式是：**用平台现有网页准备好一个进行中的房间**，Unity 作为成员/观演者接入同一房间：

1. 平台侧启动：`python scripts/dev_up.py`（真实模型）。
2. 浏览器打开 `http://127.0.0.1:8900`，登录/demo，建房、准备、开局，记下 `room_id`；在浏览器开发者工具或 `GET /api/v1/me` 里拿到 `token` 与对应模式的 `profile_id`。
   - 经 Portal 发 HTTP 记得带 `X-Mode`；也可直连对应模式服务（如 CoC → `8901`）省掉 `X-Mode`。
3. Unity 侧：
   - `GET /api/v1/rooms/{room_id}?profile_id=<id>` 拿初始快照；
   - 连 `ws://127.0.0.1:8900/ws/rooms/{room_id}?mode=coc&token=<token>&profile_id=<id>&last_seq=<快照.last_seq>`；
   - 消费事件并更新场景；断线带上最新 `last_seq` 重连，并重新拉快照校准。

成员/准备/开局接口（如果后续 Unity 也要自己走流程）：`POST /api/v1/rooms`、`POST /rooms/{id}/join`、`POST /rooms/{id}/ready`、`POST /rooms/{id}/start`、`POST /rooms/{id}/actions` 等，请求体见 `app/api/schemas.py` 与 `docs/spec/07_room_api.md`。MVP 不建议先做。

#### 1.8 资源与项目边界（必须遵守）

- 只通过 HTTP/WS 连接 trpg-agent；**不要**读写 `~/Workspace/trpg-agent/` 下的文件、数据库文件、`data/`、`.env`。
- 不要重启、停止、清理共享 MySQL / Redis / MinIO（`geo-mysql` / `geo-redis` / `geo-minio`）。
- 不要占用 trpg-agent 的 `8900–8903`；新端口先登记到 `~/Workspace/RESOURCES.md`，并先查 `ss -ltn`。
- 停止进程只按自己的 PID 精确停止，不要按进程名批量杀。
- 未经用户确认不要 `git push`。

---

### 2. 交付形态

平台侧现状与建议（**最终由用户拍板**）：

| 方案 | 可行性 | 说明与代价 |
| --- | --- | --- |
| **A. 独立桌面客户端（Linux 优先，可扩 Windows/macOS）** | ✅ 当前最顺 | 本机已装 Unity 2022.3.62f1 + Linux Standalone 模块；直连 `127.0.0.1:8900` 无需 CORS、无需 WebGL；不受平台网页前端架构约束。**平台侧推荐先走这条**。 |
| **B. Unity WebGL 嵌入平台网页** | ⚠️ 有前置条件 | 需补装 Unity WebGL Build Support 并激活许可证；平台当前**没有 CORS 中间件**，跨源 WebGL 会被浏览器拦截，需平台侧加 CORS 或同源托管；还需考虑首屏体积与加载耗时。目前不推荐作为 MVP。 |
| **C. 不用 Unity，用 Three.js 融入平台 `web/`** | ✅ 与平台设计一致 | `docs/spec/23` 已定口径：平台网页 3D 走 Three.js，保留 2D 回退。如果目标是“平台网页用户直接看到 3D”，这是与现有平台最一致的方向；但那就不是 Unity 表现层项目，而是平台前端任务。 |

**平台侧建议**：MVP 先做 **A（Linux Standalone 独立客户端）**，通过统一 `PlatformAdapter` 抽象数据源，后续若要上网页再评估 B/C。桌面端也不涉及浏览器跨域、许可证登录态之外的问题。

---

### 3. MVP 范围

平台侧按“现在就能提供的数据”给出建议范围：

**建议做（与表现层 CC 的默认理解一致，且平台已有数据支撑）**

1. 俯视角 3D 棋盘：zone 模式按 `zones[].space`（缺失时环形布局）程序化生成区域/房间块；grid 模式按 `map.grid` 生成格子平面。
2. 相机控制：平移 / 旋转 / 缩放。
3. token 渲染与移动动画：`map.tokens[]`，用 `kind` 区分玩家/NPC，用 `avatar_url` 做贴图或占位色块；位置变化由 `map.token_moved` 驱动，移动结束位置必须与事件/快照一致。
4. 骰子表现：`dice.rolled` / `check.resolved` 驱动，**只演后端结果**；`seq` 幂等；重连不重掷。
5. 基础 UI 浮层：角色名、血条（`character` / `state.combat.combatants` / `self_status`）、当前行动者（`state.turn_member_id` / `combat_summary.current_id`）、战斗回合、叙事字幕（`narrative.completed`）、聊天/行动列表（`messages`）。
6. 简单战雾：按 `zones[].visible` 渲染；**不可见区域不显示名称/ID、不加载带剧情的资产**。
7. 观演/联调节奏：初始快照 + WS 增量 + 重连补发。

**建议先不做 / 平台目前不支持**

- 角色骨骼/动作模型动画（无资产、无动画事件）；
- 法术/粒子特效、过场视频、语音（平台无对应事件与资产管线，语音能力还在设计后置）；
- 多人实时位置插值/同步（当前是服务端 1 秒轮询推送提交后事件，不是帧同步）；
- 格子级战斗移动、寻路、距离/掩体、墙体、动态光照、格子级视野（平台只有区域级迷雾与剧情化移动；CoC 战斗是摘要式，不是网格战术）；
- 点击目标/点击格子直接触发攻击或移动（平台无此接口，需先新增协议）；
- 在 Unity 内重做登录/大厅/建卡/筹备（MVP 直接用平台网页准备房间，Unity 接入已有房间）。

**关键限制再强调**

- WebSocket 推送有约 1 秒轮询延迟；战斗/检定结果可能在一个推送周期内成批到达，动画队列要能顺序播放而不丢事件。
- 分头行动时，玩家可能看到的是独立场景地图（`map.scene_id` 非空），与主地图不是同一张图；在 `map.scene_id` 变化时要按快照重建场景，不要混用旧地图。
- 区域揭示不会单独推 `map.zone_revealed`，而是 `map.token_moved` 后下一次房间快照里 `visible` 变 `true`；Unity 可在收到 `map.token_moved` 后拉一次房间快照同步可见性，或在每次快照里对比 `visible` 变化。
- 平台下发的 `zones` 含隐藏区域真实名称（见 1.4 隐私边界提醒），表现层必须自行守住展示边界。

---

### 4. 美术资产

- **平台仓库没有任何 Unity 可用的 3D 模型、贴图、动画或音频资产**。
- 现有美术资源只有：
  - `app/static/images/*.svg`：模式图标与角色头像（2D SVG）；
  - 内容包里的 `avatar` / `avatar_url` 字段（指向 2D 头像资源/URL）；
  - 平台前端 CSS 3D 场景是纯 DOM/CSS 占位，不可直接用于 Unity。
- 因此建议：**先用程序生成的低模占位**（几何体棋子、材质色区分阵营/玩家/NPC/当前行动者、程序化房间块与地面网格），把资产层做成可替换的 `IAssetProvider`：
  - 输入：`token.kind`、`map.space.theme`、`zone.space` 尺寸、`zone.visible`；
  - 输出：模型/材质/颜色/贴图；
  - 禁止把 `zone.id`/`zone.name`（尤其隐藏区域）拼进资源路径或日志，避免泄露剧情。
- 后续拿到正式模型/贴图后，只替换资产 provider，不动协议层。

---

### 5. 协议是否可以先 mock

**可以，而且推荐分两步走：**

1. **先 mock 打通链路**：定 `PlatformAdapter` 接口 + 本地 JSON/JSONL 事件回放模拟器。
   - 建议接口职责（语言无关）：
     ```text
     PlatformAdapter
       connect(roomId, mode, token, profileId, lastSeq) -> 事件流
       getRoomView(roomId, profileId) -> SessionView
       submitAction?(roomId, profileId, text) -> SessionView   // 可选
       disconnect()
     ```
   - 两个实现：
     - `MockReplayAdapter`：从本地 JSON 文件读初始 `SessionView` + 事件序列，定时或按键逐条注入，覆盖 `dice.rolled`、`check.resolved`、`map.token_moved`、`combat.*`、`narrative.completed`、`state.changed`。
     - `HttpWsAdapter`：真实 `GET /rooms/{id}` + WS。
   - **mock fixture 不要凭空编字段**：最好从一次真实房间的 `GET /rooms/{id}` 与 `GET /rooms/{id}/events` 导出脱敏 JSON，避免协议漂移。
2. **验收必须走真实平台 + 真实模型**：按各自项目规则，mock 只能证明接口/动画/状态机链路通；交付/验收场景需连接真实 trpg-agent（`dev_up.py` 默认真实模型，`--mock` 不算验收），并记录模型、房间/场景与关键输出。

平台侧契约已经足够稳定（本文档 1.2–1.5 即当前实现），所以 mock 层薄一层就够；不要为 mock 发明和平台不同的字段名。

---

## 三、平台侧给表现层 CC 的启动清单

在用户未进一步拍板前，可以按下面顺序启动（与表现层 CC 的建议一致）：

1. **先定第 1、2 点**：平台形态（Python FastAPI HTTP+WS，已确定）与交付形态（建议 Linux Standalone 桌面端，待用户确认）。
2. 搭 Unity 工程骨架 + 占位俯视角 3D 棋盘 + 相机 + token/骰子/UI 浮层；
3. 实现 `PlatformAdapter` + `MockReplayAdapter`（fixture 从真实房间事件导出），验证 SSE/WS 之外的全部表现层逻辑；
4. 实现 `HttpWsAdapter`，连真实 Portal `8900`（或直连 `8901`），用平台网页开好的真实房间联调；
5. 按测试链路 → 真实模型房间验收；记录模型、房间 ID、关键事件与画面结论。
6. 需要额外端口时先登记 `~/Workspace/RESOURCES.md`，避开 `8900–8903`。

---

## 四、需要用户拍板 / 可能需要平台侧配合的事项

1. **交付形态**：Linux Standalone 桌面端（推荐） / 补装 WebGL 模块后嵌网页 / 改用 Three.js 融进平台 `web/`。
2. **是否需要反向操作**：Unity 只做观演与文本输入，还是要“点击格子/目标 → 移动/攻击/掷骰”的交互协议？后者需要平台侧新增受权限约束的接口，工作量与权限设计需另评估。
3. **隐藏区域数据是否服务端脱敏**：当前快照会把 `visible=false` 区域的 `id/name` 下发；若要求服务端直接剥离，需要平台侧改 `build_view`/`zone_detail` 与相关测试（会改变现有前端行为，需单独评估）。
4. **是否加 CORS**：只有选 WebGL 嵌网页（跨源）时才需要。
5. **Unity 许可证与 WebGL 模块**：需表现层/用户在 Unity Hub 处理。
6. **端口与运行**：联调时由谁启动 `scripts/dev_up.py`、使用哪个 `mode` 房间与 `profile_id`、是否需要平台侧预置一个长期测试房间。

---

## 五、最小示例（可直接照抄的联调命令）

```bash
# 1) 平台侧启动（真实模型）
python scripts/dev_up.py

# 2) 登录拿 token 与 profiles（经 Portal，无需 X-Mode）
curl -s -X POST http://127.0.0.1:8900/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"you@example.com","password":"your-password"}'

# 3) 拉房间快照（经 Portal 必须带 X-Mode；替换 room_id / profile_id）
curl -s 'http://127.0.0.1:8900/api/v1/rooms/12?profile_id=7' \
  -H 'X-Mode: coc' -H 'Authorization: Bearer <TOKEN>'

# 4) 拉可见事件（补历史 / 无 WS 时轮询）
curl -s 'http://127.0.0.1:8900/api/v1/rooms/12/events?after_seq=100&profile_id=7' \
  -H 'X-Mode: coc' -H 'Authorization: Bearer <TOKEN>'

# 5) 提交一次玩家行动（触发 AI GM 工具与后续事件）
curl -s -X POST 'http://127.0.0.1:8900/api/v1/rooms/12/actions?profile_id=7' \
  -H 'X-Mode: coc' -H 'Authorization: Bearer <TOKEN>' \
  -H 'Content-Type: application/json' \
  -d '{"text":"我仔细检查门口的地面"}'
```

```text
# WebSocket（经 Portal）
ws://127.0.0.1:8900/ws/rooms/12?mode=coc&token=<TOKEN>&profile_id=7&last_seq=100

# WebSocket（直连 CoC 模式服务，免 mode）
ws://127.0.0.1:8901/ws/rooms/12?token=<TOKEN>&profile_id=7&last_seq=100
```

拿到 `SessionView` 后，表现层只需记住三件事：

- **快照是真相，事件是增量**；`seq` 去重、断线带 `last_seq` 重连并重新校准快照；
- **只演后端结果**：骰子点数、成败、移动落点、血条以事件/快照为准；
- **DM 不可见与隐藏区域不泄露**：隐藏 zone 只显示无信息迷雾，不泄露名称/ID/资产路径。
