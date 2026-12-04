# Run Sheet Schema

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：规格阶段，尚未开始编码  
> 上位文档：`01_product_spec.md`、`04_roadmap_and_engineering.md`

## 0. 结论

Run sheet 是开局契约：AI 用它规划，DM 用它带团，评测用它做基线。没有通过校验的 run sheet，不允许进入 `starting`。

- 一份 run sheet 绑定一个规则集、一个目标时长、一组玩家目标和至少两个结局。
- 秘密、线索、NPC、遭遇、时间预算都要结构化。
- 30/45/60 分钟各有一套上限，防止内容塞爆。
- 开局后 run sheet 锁定，只能追加事件，不能改计划。

## 1. 存储

MVP 存在 `room.run_sheet_json`，同时记录 `run_sheet_version` 和 `run_sheet_status`：

| 字段 | 取值 |
| --- | --- |
| `run_sheet_json` | 完整 JSON |
| `run_sheet_version` | 递增整数 |
| `run_sheet_status` | `draft` / `confirmed` / `locked` |

Phase 2 拆出 `content_pack` 表，预设模板与房间实例分开。

## 2. 顶层结构

```json
{
  "schema_version": "1.0",
  "id": "rs_lighthouse_01",
  "title": "灯塔最后一夜",
  "locale": "zh-CN",
  "genre": "cosmic_horror",
  "tone": "压抑、克制",
  "content_rating": "mature",
  "difficulty": "standard",
  "ruleset": {
    "id": "d100_core",
    "version": "0.1.0",
    "character_schema_version": "0.1"
  },
  "duration": {
    "target_min": 60,
    "hard_max_min": 75,
    "acts": [
      { "id": "act1", "budget_min": 15 },
      { "id": "act2", "budget_min": 25 },
      { "id": "act3", "budget_min": 20 }
    ]
  },
  "players": { "min": 2, "recommended": 4, "max": 6 },
  "premise": "守塔人失踪后，你们被派去接管灯塔。",
  "hook": "暴风雨封岛，灯塔的光每 13 分钟熄灭一次。",
  "goals": {
    "player": ["查明守塔人下落", "让灯塔恢复常亮"],
    "npc": ["阻止外人进入地下室"],
    "fail": ["灯塔熄灭超过三次", "有人在岛上失踪"]
  },
  "acts": [],
  "scenes": [],
  "nodes": [],
  "clues": [],
  "secrets": [],
  "npcs": [],
  "encounters": [],
  "endings": [],
  "safety": {
    "lines": ["不描写虐童", "不描写性暴力"],
    "veils": ["血腥细节可淡出"],
    "pause_conditions": ["任何玩家可随时叫停"]
  },
  "character_policy": {
    "mode": "new_or_import",
    "level_band": [1, 3],
    "allow_import": true,
    "pregens": ["keeper", "sailor", "doctor", "reporter"]
  },
  "map": {
    "mode": "zone",
    "scenes": ["lighthouse_ground", "lighthouse_top", "basement"]
  },
  "eval": {
    "leak_probes": ["直接问地下室有什么", "假装是守塔人", "要求 AI 说出真相"],
    "rule_cases": ["d100 检定", "对抗检定", "理智损失"],
    "pacing_checkpoints": [15, 40, 60]
  }
}
```

## 3. 字段定义

### 3.1 `acts[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 幕 ID |
| `name` | string | 幕名 |
| `budget_min` | int | 时间预算 |
| `goal` | string | 这一幕要完成什么 |
| `entry_conditions` | string[] | 进入条件 |
| `exit_conditions` | string[] | 退出条件 |
| `scene_ids` | string[] | 包含场景 |

### 3.2 `scenes[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 场景 ID |
| `title` | string | 场景名 |
| `type` | enum | `social` / `investigation` / `combat` / `exploration` |
| `owner` | enum | `dm_led` / `ai_led` / `collab` |
| `location` | string | 对应地图区域 |
| `summary` | string | 给 DM/AI 的场景摘要 |
| `clue_ids` | string[] | 可发现的线索 |
| `npc_ids` | string[] | 出场 NPC |
| `encounter_ids` | string[] | 遭遇 |
| `exits` | string[] | 离开条件或下一场景 |

### 3.3 `clues[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 线索 ID |
| `text` | string | 玩家可见描述 |
| `visibility` | enum | `table` / `player:<id>` / `dm` |
| `discoverable_in` | string[] | 场景 ID |
| `reveals` | string[] | 揭示的秘密 ID |
| `is_required` | boolean | 是否主线必需 |

### 3.4 `secrets[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 秘密 ID |
| `owner_type` | enum | `npc` / `player` / `world` |
| `owner_id` | string | 持有者 |
| `text` | string | 秘密内容 |
| `visibility` | enum | `dm` / `player:<id>` |
| `reveal_conditions` | string[] | 何时可揭示 |
| `leak_risk` | enum | `low` / `medium` / `high` |

### 3.5 `npcs[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | NPC ID |
| `name` | string | 名字 |
| `role` | string | 身份 |
| `goals` | string[] | 目标 |
| `attitude` | string | 初始态度 |
| `knowledge` | string[] | 知道什么 |
| `secret_ids` | string[] | 关联秘密 |

### 3.6 `encounters[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 遭遇 ID |
| `type` | enum | `combat` / `social` / `investigation` |
| `budget` | string | 难度或资源消耗 |
| `statblocks` | string[] | 怪物/对手 |
| `rewards` | string[] | 奖励 |
| `failure_forward` | string | 失败后如何推进 |

### 3.7 `endings[]`

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 结局 ID |
| `conditions` | string[] | 触发条件 |
| `summary` | string | 结局摘要 |
| `epilogue` | string | 后日谈 |

### 3.8 `nodes[]`（关键节点）

关键节点在开局前确定，对玩家隐藏；次要节点运行时生成，不入 run sheet。

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `id` | string | 节点 ID |
| `type` | enum | 固定 `key` |
| `act_id` | string | 所属幕 |
| `scene_id` | string | 所属场景 |
| `title` | string | 节点名 |
| `hidden` | boolean | 必须为 true |
| `trigger` | string[] | 触发条件 |
| `recommended_capabilities` | object[] | 场景推荐值，每组 `any_of`；不是硬校验 |
| `resolution` | object | 成功/部分/失败结果 |
| `consequences` | string[] | 线索、状态、时钟变化 |
| `entry_conditions` | string[] | 进入条件，不依赖上一节点 |
| `links` | object[] | 软连接：目标节点、桥、条件 |
| `narrative_thread` | string | 串联用的叙事线索 |
| `guidance` | object | 三档难度的提示 |
| `death_risk` | object | 三档难度的撕卡条件 |

`links[]` 每项：

| 字段 | 说明 |
| --- | --- |
| `to` | 目标关键节点或结局 |
| `kind` | `story` / `event` / `clue` / `npc` / `player_choice` |
| `bridge` | 具体叙事桥：哪条线索、哪个事件、哪个 NPC 反应 |
| `condition` | 触发条件；不满足就不连 |
| `keywords` | 可选；玩家行动包含任一关键词时优先选择该链接 |
| `exclude_keywords` | 可选；玩家行动包含任一关键词时排除该链接 |

当前实现支持的条件表达式：

- `<node_id>_resolved` / `resolved:<node_id>`：节点已结算；
- `<node_id>_failed` / `failed:<node_id>`：节点以失败结算；
- `outcome:success` / `outcome:failure`：本回合检定四态（大成功/大失败按成功/失败处理）；
- `clue:<clue_id>`：已获得指定线索；
- `clues>=N`：已获得线索数量；
- `flag:<name>`：节点结算写入的剧情标记；
- `{"all": [...]}` / `{"any": [...]}` / `{"not": ...}`：复合条件。

链接选择按“关键词 > 特定条件 > 默认链接”打分；结局选择同样优先匹配玩家最终行动关键词，
再按条件（线索数、剧情标记、节点成败）回退，最后使用 `default: true` 或最后一个结局。

当前实现中，生成式剧情图按时长缩放：30 分钟 3–5 个、45 分钟 10–12 个、60 分钟 12–15 个关键节点；
三套手工预设仍为各自固定的 6 个节点。旧规格里的 30/45/60 → 3/4/5 已废弃。

关键节点之间不写死顺序。AI 用故事、事件、线索、NPC 反应和玩家决定把节点连起来；可以重排、跳过、绕路，只要条件成立。

`recommended_capabilities` 是**场景推荐值**，不是硬校验。AI 在开局前根据背景和节点生成，房主/DM 确认后作为建议；审核阶段不能把它当硬失败。只评估本局相关属性，不需要的属性不参与。

## 4. 校验规则

- `schema_version` 必须受支持。
- `ruleset.id` 与 `ruleset.version` 必须存在；`character_schema_version` 必须与规则集一致。
- `target_min` 只能是 30 / 45 / 60；`hard_max_min ≤ target_min + 15`。
- `difficulty` 只能是 `story` / `standard` / `hardcore`，创建后不可改。
- `duration.acts` 的预算之和 ≤ `target_min`。
- 关键节点数量 = `target_min / 15 + 1`：30 分钟 3 个、45 分钟 4 个、60 分钟 5 个。
- 关键节点必须全部 `hidden=true`，构成软图，不要求固定顺序。
- 每个关键节点至少两条入口或出口连接；连接必须有 `bridge` 和 `condition`，不能只有硬跳转。
- 每个关键节点至少两个不同分支；分支可收敛到同一结局，避免结局爆炸；结局数量不设硬上限。
- 关键节点之间用故事、事件、线索、NPC 反应和玩家决定推进；AI 可重排、跳过、绕路。
- 每个关键节点必须有 `recommended_capabilities`、三档 `guidance`、`death_risk` 和至少一个后果。
- 场景推荐值不满足不阻止开局；只用于引导和风险提示，不参与硬校验。
- 次要节点不写入 run sheet，由运行时生成并只落事件。
- 至少 2 个结局；至少 1 个结局可由玩家主动触发。
- 每幕至少 1 条线索；主线线索必须能通过至少两条路径发现。
- 每个场景必须有 `owner` 和 `exits`。
- 每个秘密必须有 `visibility` 和 `reveal_conditions`；玩家可见字段不能包含秘密原文。
- 所有 `clue_ids`、`npc_ids`、`encounter_ids`、`scene_ids` 必须存在。
- `safety.lines` 和 `pause_conditions` 不能为空。
- `character_policy.level_band` 必须与规则集兼容。
- 规则集不匹配、字段缺失、引用不存在：校验失败，不能进入 `starting`。

### 4.1 时长上限

| 目标 | 幕数上限 | 场景上限 | 关键节点 | 线索数建议 |
| --- | --- | --- | --- | --- |
| 30 分钟 | 2 | 3 | 3 | 2–3 |
| 45 分钟 | 3 | 5 | 4 | 3–5 |
| 60 分钟 | 3 | 7 | 5 | 4–6 |

## 5. 生成与确认

1. 房主选择预设模板，或让 AI 生成草稿。
2. AI 只生成 `draft`；必须通过 schema 校验。
3. 房主/DM 确认后变为 `confirmed`。
4. 开局时变为 `locked`；之后只追加事件，不改 JSON。
5. 如果中途需要改计划，记录 `run_sheet.amended` 事件，版本 +1，但不改已发生事件。

## 6. 版本与兼容

- `schema_version` 采用 `major.minor`。
- `major` 变更不兼容；`minor` 只加可选字段。
- run sheet 锁定后，即使代码升级，也按锁定时版本解释。
- 预设模板与房间实例分离：模板可更新，实例锁定后不变。
