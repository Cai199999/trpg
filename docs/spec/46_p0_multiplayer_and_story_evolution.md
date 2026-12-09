# P0 多人桌与故事节奏演进（固化）

> 状态：2026-12-09 已落地第一版。  
> 目标：把“单人叙事流”推进到“可讨论、可分头、有 AI 同伴、故事有节奏”的多人桌。

## 1. 已落地能力

| 能力 | 实现 | 验证 |
| --- | --- | --- |
| 行动/讨论切换 | 消息区上方 `行动 / 讨论` 标签；讨论走 `POST /rooms/{id}/chat` | 真实模型双人 |
| 持续开麦 | 计时左侧麦克风；浏览器 `SpeechRecognition` 持续识别到讨论输入框 | 接口/静态验证 |
| 故事多拍 | 节点 `beats_required`；`resolve_node` 可返回 `partial` | 真实模型 15 次行动结局 |
| 单独行动可见性 | `visibility=solo`；行动/检定/叙事写 `player:<id>` | 真实模型双人 |
| 单独场景/地图隔离 | `solo_states` / `solo_positions`；分头时的节点与地图位置冻结 | 真实模型 |
| 归队 | `POST /rooms/{id}/rejoin` 清除私分状态 | 真实模型 |
| 公共道具可见性 | 公共道具按 `visibility` 过滤，单独行动道具只对本人可见 | 单测 |
| AI 玩家行动 | `POST /rooms/{id}/ai-actions`，真实模型生成行动并走 act | 真实模型 10.4s |
| 暗骰 | `coc_hidden_check`，`check.hidden` 只进 DM | 真实模型主动使用 |

## 2. 数据与事件契约

### 2.1 行动范围

```json
POST /api/v1/rooms/{room_id}/actions
{
  "text": "我独自检查壁炉",
  "visibility": "table" | "solo"
}
```

- `table`：行动、检定、叙事全队可见。
- `solo`：行动、检定、叙事写 `player:<profile_id>` 可见性；
  进入或继续自己的并行场景，不推进共享节点。

### 2.2 并行场景实体

`room.state_json`：

```json
{
  "scene_membership": {
    "<profile_id>": "solo:<profile_id>:<suffix>"
  },
  "scene_states": {
    "solo:<profile_id>:<suffix>": {
      "id": "solo:<profile_id>:<suffix>",
      "kind": "solo",
      "participants": [12],
      "scene_id": "hall",
      "created_at": "...",
      "state": {
        "current_node_id": "kn_01",
        "resolved_nodes": [],
        "clues": [],
        "node_beats": {},
        "clock_min": 0,
        "flags": []
      }
    }
  },
  "solo_positions": {
    "<profile_id>": "hall"
  }
}
```

- 首次单独行动时从队伍当前状态克隆一个独立场景；
- 场景可加入多名玩家：`participants` 记录参与者，事件可见性为 `scene:<scene_id>`；
- 预设故事在准备阶段只能选择本模组预设角色，不允许新建/带入其他角色；
- 准备时校验：预设故事要求角色合法且不重复；非预设故事只检查已准备玩家姓名重复；
- AI 角色不在创建房间弹窗选择，而是在准备阶段由房主逐个指定；
- 预设房间角色不能重复：主角色与 AI、AI 与 AI 之间都校验；
- AI 显示使用角色本名，旁边标注“AI 同伴”；头像使用角色头像；
- 角色名后不再显示“（预设）”“（AI）”；
- 不做严格轮转：主场景与分头场景都允许参与者自由行动；
- 不再初始化 `turn_order` / `turn_member_id`，也不返回 `NOT_YOUR_TURN`；
- 代码中保留 `TurnTimeoutWorker`，但默认关闭（`TURN_TIMEOUT_ENABLED=false`）；
- 场景有独立 `map`：`zones`、`tokens`、`grid`，与队伍共享地图分离；
- 场景拥有自己的节点、线索、多拍进度、时钟与标志；
- 单独场景可以独立推进节点（`resolve_node` 写场景 state）；
- 单独场景走到终局节点时返回 `blocked_finale`，要求归队后再进入终局；
- 队伍推进节点不会改写单独场景；
- 场景参与者共享场景 state；地图位置与已发现区域按场景同步；
- 场景有独立的 `visible_zones`，地图只对参与者揭示；
- 归队时把场景线索并入队伍线索；场景仍有其他参与者时保留；
- 直接发公开行动会自动归队。

### 2.3 多拍节点

```json
{
  "id": "kn_01",
  "beats_required": 2
}
```

`resolve_node` 返回：

```json
{
  "node_id": "kn_01",
  "partial": true,
  "beats_done": 1,
  "beats_required": 2,
  "next": null
}
```

- `partial` 时不揭示线索、不发放道具、不进入下一节点；
- 最后一拍才执行原结算；
- 单独行动返回 `solo=true`，不推进共享节点；
- 同一回合最多推进一拍。

### 2.4 事件

| 事件 | 可见性 | 用途 |
| --- | --- | --- |
| `node.beat` | dm | 多拍进度 |
| `check.hidden` | dm | 暗骰结果 |
| `map.solo_position` | dm | 单独地图位置变化 |
| `party.rejoined` | table | 归队 |

### 2.5 AI 玩家自主轮转

```json
POST /api/v1/rooms/{room_id}/ai-actions?profile_id=<host>
```

- 手动触发接口保留；
- 服务端 `AIPlayerWorker` 在 `AI_AUTOPLAY_ENABLED=true` 时后台轮转：
  - 每个房间显式 `ai_autoplay=true` 才参与；
  - 每 `AI_AUTOPLAY_INTERVAL_SECONDS`（默认 12 秒）最多执行一次；
  - 按 `ai_action_cursor` 轮转 AI 座位；
  - 房间暂停/结束/没有 AI 座位时跳过；
  - AI 待回答的问题不会由 AI 自己回答。
**铁律：AI 只能在讨论区提出提议，不能直接执行行动或替玩家做决定。**
- 不做 AI 投票；
- 每次故事 Agent 输出后，每个 AI 各提出 1 个提议；
- 按 `ai_proposal_cursor` 轮换先后顺序，所有 AI 都会轮到；
- 由 `ai_proposal_cursor` 在 AI 座位间轮转，避免总是同一个 AI 说话；
- AI 必须以当前扮演角色的姓名、职业、性格和语气提议；
- 入座后不出现“AI 调查员/冒险者”等通用称呼；
- 讨论与提议只进入讨论频道，不进入 GM 上下文；
- AI 提议写入 `ai_proposals`，状态 `proposed`，不执行；
- 是否采纳由玩家在讨论中自行决定，平台不设“采纳/跳过”按钮；
- AI 提议以事件日志为准去重；
- 玩家行动提交后、GM 输出前，AI 不插话；
- 开场旁白写出前，AI 不提议；
- 房间设置可关闭“AI 自动提议”；关闭后 AI 仍可在讨论区对话；
- AI 只能使用普通玩家也能看到的公开叙事/讨论与自己的角色卡；
- AI 不得看到 DM 私密、暗骰、其他玩家私密消息；
- AI 不得向其他玩家透露自己的暗线/任务，除非故事 Agent 明确要求；
- 生成文本会检查并替换角色暗线原文；
- AI Agent 只生成“玩家想做什么”，不生成 GM 叙事、不掷骰；
- 行动由 `GameService.act(member_id=..., visibility="table")` 执行；
- 加入 AI 座位时自动开启该房间的 `ai_autoplay`。

## 3. 规则与边界

> 真实 CoC 并没有“每人一次行动”的官方硬规则：调查阶段通常由守秘人引导玩家自由发言，
> 战斗才按 DEX 顺序；本平台不做“每人一次”的严格轮转。

- 单独行动隔离“并行场景状态 + 地图位置 + 消息可见性”；
- 共享节点、队伍线索与主线结局仍只由公开行动推进；
- 单独场景可以独立推进节点与获得线索，但终局必须归队；
- 单独行动中的属性/道具变化仍写角色卡（个人资源是私有的）；
- 公开背包列表按 `visibility` 过滤；单独行动创建的公共道具只对本人可见；
- AI 玩家没有 profile，按 `member_id` 参与行动；
- 讨论频道是文字 + 本地语音转文字，不是实时音频；
- 人类玩家可以在讨论区指定 AI 同伴对话；AI 以角色身份回应，仍守密；
- 右上角齿轮打开房间设置，仅影响当前房间；
- `settings.ai_auto_proposal` 控制自动提议，关闭后仍可对话。

## 4. 仍未完成 / 下一步

1. **投票覆盖**：投票人数封顶并轮转，单个 AI 不一定每轮都被问到；
2. **动画细节**：场景地图已有逐格移动动画，但还没有寻路/多段移动；
3. **AI 提议执行**：AI 只提议不执行，是否采纳完全由玩家讨论决定；
4. **战斗与疯狂**：闪避/反击、贯穿、重伤/濒死、不定期疯狂表；
5. **幸运消费与推骰**；
6. **P1 评测**：真实模型飞轮加入分头行动覆盖率、AI 行动质量、多拍完成率。

## 5. 验证

- 全量测试：`523 passed`
- 层检查：11 层 / 108 模块 / 未归属 0
- 真实模型：
  - 两名玩家加入同一分头场景，互相可见，房主不可见；
  - 主场景自由行动：玩家二可以先行动，不返回 `NOT_YOUR_TURN`；
  - 场景地图独立：`map.scene_id`、场景名、独立 token 与可见区域；
  - 甲归队后场景保留给乙；
  - AI 42 秒内产生 9 条 AI 桌聊、2 次独立投票、2 次真实行动；
  - 两名 AI 分别以自己角色立场发言和投票；
  - 超时：第一次提醒并延长 45 秒，第二次才跳过；
  - 每次 GM 输出后整队只生成 1 条提议，不投票；
  - 开局后艾达提议；房主行动后轮到卢卡斯提议；
  - AI 直接执行数 0；
  - 创建房间时预设 AI 角色为艾达/卢卡斯，显示为角色名（AI），头像为角色头像。
