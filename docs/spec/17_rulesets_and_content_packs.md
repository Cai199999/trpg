# 规则系统与内容包

> 版本：v1.0  
> 更新：2026-12-03  
> 状态：已实现；冻结基线 v1.0 的扩展，不改原有房间/事件语义

## 0. 结论

- 平台采用“**规则引擎 + 内容包**”双层模型：机制在 Python 引擎，模组与数据在 JSON 内容包。
- 三套规则：`coc7e@1.0`、`dnd5e_srd@5.1`、`custom_d100@1.0/2.0`。
- 一个账号下三条独立档案（`profile`）：CoC / DnD / 自定义；角色库、对局档案、偏好、昵称头像隔离。
- 房间建房时一次性锁定规则版本、内容包版本与模组；旧房间不随默认版本变化。
- 自定义 v2 的差异由内容包 `mechanics` 配置驱动，重点是“规则可更新”。

## 1. 分层

```text
API (FastAPI)
  -> Application (RoomService / ProfileService / CatalogService / GameService)
     -> Domain (RuleSet Protocol / content dataclass / views / errors)
        -> Rulesets (coc7e / dnd5e / custom_d100)
     -> Infrastructure (SQLAlchemy / Alembic / ContentPackLoader / LLM)
```

### 1.1 RuleSet 协议

`app/domain/rulesets/base.py`：

| 方法 | 职责 |
| --- | --- |
| `character_schema()` | 返回角色卡 JSON schema 描述 |
| `validate_character(sheet, pack)` | 校验并返回规范化角色 |
| `initial_character(pregen, options, pack)` | 默认角色/预制卡 |
| `validate_run_sheet(run_sheet, pack)` | 模组结构校验 |
| `initial_state(run_sheet, party)` | 房间初始状态 |
| `resolve_check(request, actor, rng)` | 检定/理智/攻击/法术 |
| `apply_effects(actor, effects)` | HP/MP/SAN/法术位/休息等 |
| `build_panel(sheet, state)` | 玩家面板 `PanelSpec` |
| `tool_specs(pack)` | 工具白名单与参数 schema |
| `prompt_fragment(module, scene, state, mode)` | 规则提示词片段 |

引擎不写数据库、不访问 Web、不读文件系统；事件与可见性由应用层负责。

### 1.2 独立检定层

`app/application/check_service.py` 把一次检定拆成三步：

```text
工具参数（skill/dc/attack/sanity…）
  -> CheckService.build_request()  生成 CheckRequest（含内容包 mechanics）
  -> ruleset.resolve_check()       引擎判定：掷骰、成功等级、效果
  -> ruleset.apply_effects()       检定附带效果（如 SAN 损失）
  -> CheckOutcome.to_payload()     统一事件 payload
```

`ToolRegistry` 只剩“持久化 + 写事件”，不再理解具体规则。这样：

- d100 与 d20 的判定差异完全在引擎里；
- 检定附带效果（理智、法术位）走同一条通道；
- 单测可以直接调用 `CheckService`，不需要数据库。

**roll-under 语义**（CoC/自定义 v1）：`掷出值 ≤ 目标` 且 `≤ DC` 才成功。
所以 `52` 对 `42` 必然失败；v1 的详情会写成
`掷出 52 > 目标 42；掷出 52 > DC 50，失败`，不再显示误导性的 `≤`。

### 1.3 检定状态机与两阶段行动

引擎的 `degree + success` 归一成四态（`app/domain/rulesets/states.py`）：

| 状态 | 含义 | 来源示例 |
| --- | --- | --- |
| `critical_failure` | 大失败 | CoC `fumble`（100，或目标<50 时 96–99）；DnD 自然 1 |
| `failure` | 失败 | 掷出值超过目标/DC/AC |
| `success` | 成功 | CoC 常规/困难/极难成功；DnD 命中 |
| `critical_success` | 大成功 | CoC `01`；DnD 自然 20 |

一次行动可能有多个检定，`aggregate_states()` 取“最坏”的状态作为叙事基调
（大失败 > 失败 > 大成功 > 成功），避免失败被成功叙事覆盖。

行动循环改为两阶段：

```text
1. plan    LLM 只输出 tool_calls，不写叙事
2. execute 工具执行，check.resolved 事件写入四态 state
3. narrate 把 check_state + tool_results 交给 AI，按状态写叙事
4. 写 narrative.completed（含 check_state）
```

Mock 脚本用 `narration_by_state` 为四个状态提供不同文本；
DeepSeek prompt 在 narrate 阶段明确要求“失败/大失败不得写成成功”。

## 2. 数据模型

### 2.1 新增表

| 表 | 关键字段 |
| --- | --- |
| `ruleset` | `id`、`name`、`family`、`status`、`description` |
| `ruleset_version` | `ruleset_id`、`version`、`engine_key`、`character_schema_version`、`status`、`is_default`、`capabilities_json`、`license_json` |
| `profile` | `user_id`、`slot`（coc/dnd/custom）、`family`、`display_name`、`avatar_url`、`preferences_json` |
| `user_identity` | 登录身份占位（本轮不启用邮箱密码） |
| `user_preference` | `active_profile_id` 与账号级偏好 |
| `character_revision` | 角色卡历史版本 |
| `session_archive` | 挂 `profile_id` 的对局档案 |

### 2.2 版本绑定

- `room`：`ruleset_id`、`ruleset_version`、`character_schema_version`、`content_pack_id/version`、`module_id`、`host_profile_id`、`visibility`、`allow_late_join`、`allow_custom_character`、`tags_json`、`story_source`。
- `character`：`profile_id`、`ruleset_version`、`content_pack_id/version`、`version`。
- `room_character`：同一组版本 pin + `snapshot_json`（冻结快照）+ `state_json`（实时状态）。
- `event`：新事件写入 `ruleset_id/ruleset_version`；历史事件保持 NULL，回放按 room 解析。

### 2.3 迁移

| 版本 | 内容 |
| --- | --- |
| `0001_baseline` | 重构前 7 张表 |
| `0002_ruleset_catalog` | 规则目录与版本 seed |
| `0003_profiles` | 档案、身份占位、偏好、角色修订；回填三条档案 |
| `0004_version_bindings` | 对局档案；房间/角色/快照/事件/场景版本列与回填 |
| `0005_constraints_indexes` | 档案、版本、座位索引 |

`init_db()` 自动处理空库、无版本旧库（先 stamp）与已版本库。

## 3. 规则版本目录

| ruleset_id | version | engine_key | 状态 | 默认 |
| --- | --- | --- | --- | --- |
| `coc7e` | `1.0` | `coc7e_v1` | active | 是 |
| `dnd5e_srd` | `5.1` | `dnd5e_srd_v1` | active | 是 |
| `custom_d100` | `2.0` | `custom_d100_v2` | active | 是 |
| `custom_d100` | `1.0` | `custom_d100_v1` | legacy_selectable | 否 |
| `d100_core` | `0.1.0` | `custom_d100_v1` | alias | 否 |

旧房间 `d100_core@0.1.0` 通过别名解析到 v1 引擎，事件与快照不迁移。

## 4. 内容包契约

```text
app/content/packs/<pack_id>/
  manifest.json
  NOTICE.md
  schemas/character.schema.json
  schemas/run_sheet.schema.json
  modules/<module_id>.json
  pregens/<pregen_id>.json
  mock/<module_id>.json
  data/{skills,weapons,mechanics}.json
```

manifest 必填：

- `manifest_version`、`id`、`version`、`kind`、`title`、`description`；
- `ruleset.{id,supported_versions,character_schemas}`；
- `license.{spdx,name,attribution,notice_file,compatibility_notice}`；
- `requires_engine`；
- `modules[]`（id、path、schema_version、title、duration、players、mock_script）；
- `character_schema`、`run_sheet_schema`、`pregens[]`、`tools.allow[]`。

校验：

- manifest 走 JSON Schema；
- 路径必须在包根内，拒绝绝对路径、`..` 与符号链接逃逸；
- 模组 `ruleset.id` 必须与包一致；
- mock 脚本只能调用 `tools.allow` 中的工具；
- `dnd5e_srd` 强制 `CC-BY-4.0` + attribution + NOTICE；
- `coc7e` 强制非官方兼容声明。

## 5. 三套规则第一版范围

### CoC 7e

- 八属性、派生 HP/MP/SAN/MOV/闪避/伤害加值；
- d100 roll-under、困难/极难、奖励/惩罚骰、成功等级；
- 理智检定与损失、单次 ≥5 临时疯狂提示；
- 对抗、最小攻击/伤害、急救；
- 原创《第十三声钟》；
- 原创四人预设《黑鸦堡的第七个梦》（含玩家设计的私家侦探威廉·哈珀，仅在该模组出现）。

### D&D 5e SRD 5.1

- 六属性、调整值、熟练加值、AC/HP/先攻/速度；
- d20 技能/属性检定、豁免、优势/劣势；
- 攻击 vs AC、自然 20 暴击、伤害骰翻倍；
- 法术攻击与法术位消耗、长休恢复；
- 原创《灰石誓约》，带 CC BY 4.0 署名。

### 自定义 d100

- v1：旧灯塔行为，现有测试与旧房间兼容；
- v2：从 `mechanics.json` 读取难度档位（regular/hard/extreme），
  房间默认 v2，旧房间固定 v1。

## 6. API

```text
GET  /api/v1/me
GET  /api/v1/me/profiles
POST /api/v1/me/profiles/ensure
POST /api/v1/me/active-profile
PATCH /api/v1/profiles/{id}
GET  /api/v1/me/lobby?profile_id=
POST /api/v1/me/lobby/match
GET  /api/v1/me/characters/form?profile_id=
POST /api/v1/me/characters
POST /api/v1/me/characters/import
POST /api/v1/me/characters/dedupe?profile_id=
POST /api/v1/me/characters/chat
GET  /api/v1/rulesets
GET  /api/v1/content-packs?ruleset_id=&ruleset_version=
GET  /api/v1/content-packs/{pack_id}/{pack_version}/modules/{module_id}
POST /api/v1/rooms
PUT  /api/v1/rooms/{id}/character
POST /api/v1/rooms/{id}/join
POST /api/v1/rooms/{id}/ready
POST /api/v1/rooms/{id}/reconnect
GET  /api/v1/rooms/{id}?profile_id=
GET  /api/v1/rooms/{id}/events?after_seq=&profile_id=
GET  /api/v1/rooms/{id}/zones/{zone_id}?profile_id=
POST /api/v1/rooms/{id}/start
POST /api/v1/rooms/{id}/pause
POST /api/v1/rooms/{id}/resume
POST /api/v1/rooms/{id}/end
POST /api/v1/rooms/{id}/cancel
POST /api/v1/rooms/{id}/actions
WS   /ws/rooms/{id}?last_seq=&profile_id=
```

### 6.1 三套独立大厅

选择模式后先进入该档案的**独立大厅**，与对局视图彻底分离。`LobbyService` 返回：

- `background` / `tags`：三套大厅各自的视觉风格与标签；
- `ruleset` / `module` / `pregen`：当前规则、入门模组与预制卡；
- `official_presets`：官方预设模组列表，每项带该模组自己的 `pregens`；预制卡按 `module_ids` 隔离；
- `rooms`：同一规则系统下的开放房间（含 `mine`、人数、房主）；
- `character_panel`：按规则引擎生成的属性预览（CoC/DnD/自定义各不相同）；
- `characters`：当前档案角色库；
- `features.graveyard`：**仅 DnD 与自定义为 true**，CoC 不显示墓地；
- `graveyard`：该档案中 `status=dead` 的角色。

大厅交互：

- 快速匹配 / 创建房间；**官方预设只在“创建房间”弹窗里选择**；
- 创建房间可选择官方预设、房间标题与难度；
- 房间号或标题搜索开放房间；
- 右上角人头图标打开好友抽屉，角色图标打开“我的角色”抽屉；
- 角色面板（属性/技能/资源）只在对局房间里显示，不在大厅；
- AI GM 与玩家头像只在房间（对局视图）显示；
- 好友与角色库能力三套大厅共用，只有规则专属属性与墓地区别。

### 6.2 匹配、房间上限与故事实例

- `POST /me/lobby/match` 接收偏好标签：
  - 优先复用同一档案、同标签、等待中的房间；
  - 否则按默认规则/模组创建新房间，并把标签写入 `room.state_json.tags`。
- 测试阶段房间上限由 `TEST_ROOM_LIMIT` 控制（默认 10）：
  - 建房前保留最新 `N-1` 个房间；
  - 超出部分连同事件、成员、角色快照、场景与档案一并删除。
- 预设模组只作为模板：
  - `StoryService` 为每个房间深拷贝模组并注入 `instance.id/seed/detail`；
  - 开场白追加本局细节；
  - `room.state_json.story_instance_id` 记录实例；
  - Mock/LLM 使用房间实例化后的 opening，不复用全局模板状态。

### 6.3 角色创建与角色 Agent

- `GET /me/characters/form` 返回：
  - 当前规则、默认角色卡、按规则生成的分段表单；
  - CoC：属性/技能/背景；DnD：种族/职业/等级/属性/技能熟练；自定义：基础属性/技能/背景。
- `POST /me/characters` 校验并保存角色卡，同时写入 `character_revision`。
  - 幂等：同档案 + 同规则 + 同名字 + 完整角色卡一致时，返回已有角色，不重复创建。
  - 隔离：角色库按 `profile_id` 查询，不同模式档案互不相通；跨规则集导入会被拒绝。
  - `POST /me/characters/dedupe`：软删除同档案下完全相同的重复角色，保留最早一条。
- `POST /me/characters/import` 校验导入角色的规则集版本后保存。
- 角色卡支持 `avatar`（前端上传为图片 data URL；未上传时使用模式预设头像）。
- 角色展示不再只显示职业：角色库与等待区卡片显示头像、名称、下面小字显示背景/职业。
- `POST /me/characters/chat` 是角色 Agent 的多轮入口：
  - 客户端提交完整 `messages` 与当前 `draft`；
  - 服务端不保存会话状态（A2A 风格）；
  - 返回 `reply`、`sheet`、`ready`；
  - Mock 下确定性引导；配置 DeepSeek 后走真实模型。
- 入口：
  - 大厅“我的角色”抽屉：创建角色、导入角色；
  - 房间等待区：选择/创建角色；创建房间弹窗不再新建角色。

### 6.4 个人中心

- 大厅右上角用户图标打开“个人中心”抽屉；
- 当前展示账号标识、三条档案与当前档案；
- 偏好、隐私、通知、训练授权等后续接入。

### 6.5 标签驱动房间与生成式故事（已实现）

房间不再强制官方预设与标题：

- `story_source=preset`：使用内容包官方预设；房间标题留空时使用该模组标题，选择预设不再自动把标题填成模组名；
- 预设角色按模组隔离：选择预设故事时可从该模组的 `pregens` 中选一个，跨模组调用会被服务端拒绝；
- `story_source=generated`：用元素 / 风格 / 机制标签生成 3 节点短局；
- 标题可选，留空由标题生成器产出自然标题（地点 + 物/形容词组合，不再拼接“标签·标签”）；
- 创建房间不选角色；角色在进入房间后的等待区选择/创建。

标签目录（`app/domain/tags.py`）：

| 类别 | 示例 |
| --- | --- |
| `element` 元素 | 宇宙恐怖、奇幻、悬疑、都市怪谈、赛博朋克、民国、武侠、海洋、雪原、古堡、列车、校园、宫廷… |
| `style` 风格 | 黑暗、轻松、史诗、快节奏、慢热、角色驱动、沙盒 |
| `mechanic` 机制 | 调查、战斗、解谜、社交、潜行、生存、追逐、恐怖、理智、资源管理 |

房间设置（`room` 新字段，迁移 `0006_room_settings`）：

- `visibility`：`public` / `private`；公开房间进大厅，私人房间凭房间号加入。
- `allow_late_join`：是否允许中途加入。
- `allow_custom_character`：是否允许自带卡；false 时只允许预制卡。
- `tags_json`：房间标签。
- `story_source`：`preset` / `generated`。

生成流程：

1. `StoryGeneratorService` 用标签生成 premise/opening/NPC/节点/结局/scene；
2. `StoryService` 再为每个房间注入独立实例；
3. 标签写入 `room.state_json.tags` 与 `room.tags_json`；
4. `ContextService` 把标签作为 `story_tags` 注入上下文；
5. `OpenAICompatibleClient` 在 system prompt 中把标签声明为“元素与锚点”；
6. 生成式故事自带 `mock_script`，无内容包模组也能在 Mock 下跑通。

仍待补：标签搜索索引、跨规则集标签过滤、元素标签专属 Agent、房间号加入 UI。

### 6.6 GM 叙事约束与 LLM 降级（已实现）

- 生成式故事会把角色姓名与背景写入 premise/opening 与 NPC 知识，作为 GM 的故事锚点。
- Agent system prompt 明确要求：
  - 结合角色背景、动机与已发生事实；
  - 不替玩家做决定；
  - 不主动揭示秘密、结局或节点真相，只通过线索、NPC 反应与环境引导。
- 写入玩家频道前经过 `NarrationGuard`：
  - 命中 NPC 秘密原文 → 替换为“……”并写 `narration.flagged`（仅 DM 可见）；
  - 命中节点 ID → 替换为“某处”并标记。
- LLM 调用失败（网络/配额/解析）不再 500：
  - 降级为房间开场或占位叙事；
  - 写 `llm.fallback`（DM 可见）事件。
- LLM 调用已移出数据库事务，避免 DeepSeek 慢请求锁住 SQLite 与 WebSocket 轮询。

### 6.7 P0：多人房间与事件可见性（已实现）

- 房间状态机：`lobby → playing → paused/ended/cancelled`；`voting/starting/wrapping/closed` 预留。
- 多人加入：
  - `POST /rooms/{id}/join`，写入 `room_member` + `room_character` + 场景 token；
  - `POST /rooms/{id}/ready` 切换准备状态；
  - 房主才能 `start/pause/resume/end/cancel`；
  - 开局要求人数 ≥ `min_players` 且全员准备。
- 行动归属：`profile_id` 决定当前成员；行动、检定、角色面板都使用该成员的 `room_character`。
- 地图格式：
  - CoC / 自定义使用 zone 地图；
  - DnD 使用 grid 地图占位，参考常见 VTT 的网格/token 结构，导入格式预留；
  - 详见 `docs/spec/19_map_formats.md`。
- 地图区域可点击查看详情：
  - `GET /rooms/{id}/zones/{zone_id}` 按当前时间、故事标签与已发现线索实时生成描述；
  - 未探索区域只返回“迷雾”提示；
  - 生成式故事的 zone 自带标签化 `detail` 作为锚点。
- 角色展示：
  - 房间侧栏顶部显示角色头像（`sheet.avatar`，未上传使用预设头像）；
  - 属性字段显示“英文缩写 + 中文大意”，如 `STR 力量`、`WIS 感知`。
- 玩家可见事件：
  - 排除 `channel=dm`；
  - 只保留 `visibility=table/public/player:<id>`；
  - `GET /rooms/{id}/events?after_seq=` 支持增量补发；
  - `POST /rooms/{id}/reconnect` 返回视图与 `last_seq`。
- WebSocket：`/ws/rooms/{id}?last_seq=&profile_id=`；
  - P0 用 1 秒轮询数据库推送新增可见事件；
  - 前端收到事件后刷新视图，并保留 HTTP 轮询兜底。
- 尚未包含：投票、DM 双频道、赛后 10 分钟、封房、AI 补位。

房间视图包含：

- `ruleset`：id、version、engine_key、license/attribution；
- `module`：内容包与模组；
- `character_panel`：通用 `PanelSpec`；
- 旧 `character` 扁平字段保留一个版本兼容。

## 7. 许可

- DnD：CC BY 4.0，必须署名；见 `core_dnd5e_srd/NOTICE.md`。
- CoC：只做机制与原创表述，非官方兼容；发布前建议改中性名。
- 自定义：trpg-agent 原创。
- 根目录 `NOTICE.md` 汇总。

## 8. 验收

- [x] 空库/旧库迁移与回填无损。
- [x] 三套规则引擎单测与黄金流程。
- [x] 档案隔离与切换；角色库按档案隔离。
- [x] 新建自定义房间默认 v2；旧房间固定 v1；跨版本角色被拒。
- [x] 内容包 manifest、路径、许可、mock 工具校验。
- [x] 玩家视角不返回 DM 秘密。
- [x] 动态面板由 `PanelSpec` 驱动。
- [x] 全量测试与 black 通过。

## 9. 待办

- 完整 SRD 职业/法术/怪物图鉴与 CoC 技能/法术/疯狂表；
- 角色库创建/导入/版本迁移 UI；
- 对局档案导出与赛后流程；
- 房主 DM + 双频道、好友、语音、墓地；
- 真实登录与三档案绑定；
- 对局档案与规则版本的审计报表。
