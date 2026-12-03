# 2026-12-03 三规则系统重构记录

> 状态：CoC / DnD / 自定义三模式、三档案、内容包、版本锁定均已落地  
> 基线：冻结 v1.0 的语义不变；旧灯塔房间通过别名继续可玩  
> 测试：80 passed；black 通过

## 1. 本次目标

把单规则原型重构成“规则引擎 + 内容包”平台：

- 三种模式：CoC 7e 兼容、D&D 5e SRD 5.1、自定义 d100；
- 一个账号下三条独立档案（角色库、对局档案、偏好、昵称头像隔离）；
- 第一版核心机制 + 每套一个原创入门模组；
- 自定义 v1/v2 并存，旧房间锁定原版本；
- 内容包可替换，不把官方/自定义内容写死在代码里。

## 2. 已确认的产品决策

| 决策 | 结论 |
| --- | --- |
| 子账号 | 同一 user 下三条 profile，不单独登录 |
| 规则深度 | 核心机制 + 入门模组 |
| 内容来源 | DnD 用 SRD 5.1（CC BY 4.0）；CoC 只做机制与原创表述；同时做内容包接口 |
| 自定义版本 | v1/v2 并存，新房间默认 v2，旧房间固定 v1 |
| 自定义 v2 | 重点是“可更新的能力”，机制由内容包配置驱动 |
| 账号范围 | 仅档案模型 + 切换，登录仍用 demo 用户 |
| DnD 版本 | SRD 5.1 |
| 命名 | 开发期用 CoC/DnD，发布前改中性名 |

## 3. 实施阶段与提交

| 阶段 | 内容 | 提交 |
| --- | --- | --- |
| P0 | Alembic 基线、旧库自动 stamp、迁移测试 | `13b4b36` |
| P1 | RuleSet 协议、规则注册表、内容包 loader | `57a065d` |
| P2 | ruleset/profile/archive 表、迁移 0002–0005、档案与规则目录 API | `69b850e` |
| P3 | 旧 d100 封装为 v1 引擎、工具网关、动态上下文、灯塔内容包 | `458311a` |
| P4 | CoC 7e 核心、原创《第十三声钟》、RoomService | `269a5af` |
| P5 | DnD 5e SRD 5.1 核心、原创《灰石誓约》、CC BY 署名 | `91a44a9` |
| P6 | 自定义 v2 配置化、版本锁定、POST /rooms 与内容包 API | `1ef2bc9` |
| P7 | 前端档案切换、动态 PanelSpec 渲染、许可展示 | `4d51934` |
| P8 | README、NOTICE、规格 17、模型文档与最终验收 | 本次提交 |

## 4. 架构与关键文件

```text
app/domain/rulesets/   RuleSet 协议、CheckRequest/Result、PanelSpec、ToolSpec
app/rulesets/
  coc7e/               d100 roll-under、奖励惩罚骰、理智、对抗、战斗
  dnd5e/               d20、优势劣势、AC/HP、攻击暴击、法术位、长休
  custom_d100/         v1 旧行为；v2 配置化难度档位
app/application/
  room_service.py      建房：档案 + 规则版本 + 内容包 + 模组 + 角色
  profile_service.py   三条档案与切换
  catalog_service.py   规则目录
  context_service.py   注入规则提示、工具目录、Mock 脚本
app/infrastructure/content/loader.py   manifest 校验、路径安全、许可校验、缓存
app/content/packs/    custom_lighthouse / core_coc7e / core_dnd5e_srd
migrations/           0001_baseline → 0005_constraints_indexes
```

## 5. 数据与版本语义

- `ruleset_version` 目录：CoC 1.0、DnD 5.1、自定义 2.0（默认）/1.0（legacy）/d100_core 0.1.0（alias）。
- 房间建房时锁定：`ruleset_id/version`、`character_schema_version`、`content_pack_id/version`、`module_id`。
- 角色与 `room_character` 复制同一组 pin；`snapshot_json` 冻结，实时状态写 `state_json`。
- 事件追加时写入规则版本；历史事件保持 NULL，按 room 解析。
- 旧 `data/trpg.db` 自动 stamp `0001_baseline` 后升级；迁移演练确认 1 user / 4 rooms / 4 characters / 63 events 无损。

## 6. 三套规则第一版

### CoC 7e（原创《第十三声钟》）

- 八属性与派生 HP/MP/SAN/MOV/闪避/伤害加值；
- d100 roll-under、困难/极难、奖励/惩罚骰、01/100/96–99 规则；
- 理智检定与损失、单次 ≥5 临时疯狂提示；
- 对抗、最小攻击/伤害、急救；
- 技能、理智、战斗面板。

### D&D 5e SRD 5.1（原创《灰石誓约》）

- 六属性/调整值/熟练、AC/HP/先攻/速度；
- d20 检定/豁免、优势劣势、自然 20 暴击；
- 攻击 vs AC、伤害骰翻倍、法术位消耗、长休；
- manifest/NOTICE/README/UI 均带 CC BY 4.0 署名。

### 自定义 d100

- v1：旧灯塔行为完全保留；
- v2：从 `custom_lighthouse/data/mechanics.json` 读取难度档位；
- 新房间默认 v2，旧房间固定 v1；跨版本角色卡被拒。

## 7. 验证

- `pytest -q`：**80 passed**
- `black --check app tests migrations`：通过
- 迁移：空库 upgrade/downgrade/upgrade；旧库 stamp+upgrade；真实库副本无损
- 三套黄金流程：灯塔 v1/v2、第十三声钟、灰石誓约
- 档案隔离、版本锁定、建房 API、内容包许可、可见性隔离均有测试
- 前端 JS `node --check` 通过；静态资源契约测试通过

## 8. 已知限制

- 未实现完整邮箱/密码登录；当前仍是 demo 用户 + 三档案。
- DnD 只覆盖 SRD 5.1 入门子集，不含完整职业/法术/怪物。
- CoC 只覆盖核心机制，不含全技能/法术/疯狂表；未接 Chaosium 授权。
- 地图仍以 zone 为主，grid 只保留契约。
- 对局档案导出、赛后流程、好友、语音、墓地、房主 DM 双频道未实现。
- 发布前需把对外名称改为“宇宙恐怖 d100 / d20 奇幻”。

## 9. 追加：独立检定层与四态状态机

- 新增 `app/application/check_service.py`：工具参数 → CheckRequest → 引擎判定 → 附带效果 → 统一 payload。
- `ToolRegistry._handle_check` 只负责持久化与事件，不再理解具体规则。
- 新增 `app/domain/rulesets/states.py`：大失败 / 失败 / 成功 / 大成功四态；
  多检定取最坏状态作为叙事基调。
- 行动循环改为两阶段：plan 只出工具 → 执行并得到四态 → narrate 按状态写叙事。
  失败不再复用成功文本；`narrative.completed` 记录 `check_state`。
- Mock 脚本增加 `narration_by_state`；DeepSeek prompt 在 narrate 阶段强制按状态叙事。
- 修正 v1 检定详情：`52` 对 `42` 不再显示误导性的 `≤`，改为
  `掷出 52 > 目标 42；掷出 52 > DC 50，失败`。
- 新增 `tests/test_check_service.py`、`tests/test_check_state.py`；全量 **89 passed**。

## 10. UI：登录后的模式选择页

- 移除顶部档案切换条，改为全屏“今天想玩什么？”选择页。
- 三张卡片：原创 SVG 插画 + 标题 + 一段描述（CoC / DnD / 自定义）。
- 悬停卡片高亮，其余两张模糊；点击后写入 active_profile 并进入主界面。
- 大厅玩家栏下方提供“切换模式”按钮，可随时重新打开选择页。

## 11. 三套独立大厅

- 大厅与对局拆成两个独立视图，不再嵌套对话。
- CoC / DnD / 自定义各有背景、标签与规则专属角色面板。
- 大厅包含：快速匹配、创建房间、开放房间列表、房间号/标题搜索。
- 官方预设移入“创建房间”弹窗；角色预览只在对局房间内显示。
- 右上角图标打开“好友”和“我的角色”抽屉，不再堆在页面底部。
- AI GM 与玩家头像只在房间（对局视图）显示。
- 好友与角色库能力三套大厅共用。
- 仅 DnD 与自定义大厅显示墓地；CoC 不显示。
- 新增 `GET /me/lobby?profile_id=`、`LobbyRepository` 与 `LobbyService`。
- 大厅提供“切换模式”；游戏中提供“返回大厅”。
- 全量 **94 passed**。

## 12. 追加：房间上限、故事实例、匹配偏好与角色创建

- 测试阶段每个档案最多保留 10 个房间，`TEST_ROOM_LIMIT` 可配；超出自动删除最旧房间及子数据。
- `StoryService` 为每个房间生成独立 `story_instance`（seed + 本局细节），开场白与上下文不再复用全局模板。
- 快速匹配改为先选偏好标签，再按标签复用等待房间或创建新房间；房间标签写入 `state_json.tags`。
- 创建房间弹窗支持官方预设、标题、难度、角色来源（预制卡/角色库）与标签。
- 新增角色创建页与角色 Agent：
  - 三套规则各自的表单；
  - 多轮 Agent 对话，Mock 确定性、DeepSeek 可接入；
  - 可应用建议并保存到角色库；
  - 入口在大厅“我的角色”和创建房间弹窗。
- 右上角新增个人中心入口（占位）。
- 全量 **103 passed**。

## 13. P0：多人房间与事件可见性

- 房间状态机：`lobby → playing → paused/ended/cancelled`，非法转移返回 `ROOM_STATE_INVALID`。
- 新增 `join/ready/start/pause/resume/end/cancel`。
- 全员准备且人数达标才能开局；房主才能控制房间。
- 行动按 `profile_id` 归属成员，角色面板与工具使用该成员的 `room_character`。
- 玩家可见事件过滤 DM 频道，只返回 table/public/player:<id>。
- `GET /rooms/{id}/events?after_seq=` 增量补发；`reconnect` 返回视图与 `last_seq`。
- 新增 WebSocket `/ws/rooms/{id}`，P0 以 1 秒轮询推送新增可见事件；前端保留 HTTP 轮询兜底。
- 大厅房间支持“加入”；房间内新增等待区、准备/开始/取消/暂停/继续/结束按钮。
- 全量 **108 passed**。

## 14. 标签驱动建房、房间设置与角色入口调整

- 创建房间不再强制官方预设与标题。
- 新增 `StoryGeneratorService`：按元素/风格/机制标签生成 3 节点短局与 Mock 脚本。
- 新增标签目录 `app/domain/tags.py` 与规格 `docs/spec/18_tag_taxonomy.md`。
- 房间新增设置（迁移 `0006_room_settings`）：
  - `visibility` 公开/私人；
  - `allow_late_join`；
  - `allow_custom_character`；
  - `tags_json`、`story_source`。
- 标签写入房间并注入 Agent 上下文作为元素锚点。
- 创建房间弹窗支持：故事来源、可选标题、时长、可见性、中途加入、自带卡、主持模式、标签。
- 我的角色抽屉新增创建角色与导入角色；导入校验规则集。
- 创建角色移入房间等待区；等待区支持换卡/创建角色；创建房间弹窗不再新建角色。
- 修复 `el.gameMain` undefined。
- 全量 **114 passed**。

## 15. 标签分模式、房间筛选、头像与叙事鉴权

- 标签按模式过滤：CoC 只保留宇宙恐怖/神秘学/邪教/疗养院等；DnD 只保留奇幻/地城；自定义才提供赛博朋克/武侠/校园等宽题材。
- 快速匹配与创建房间共用同一套标签目录；开放房间支持按标签筛选。
- 等待区“使用此角色”按钮移除，角色下拉选中即生效。
- 创建角色页新增圆形头像上传（中心加号），未上传使用模式预设头像。
- 修复开局 500/卡死：
  - LLM 失败降级为占位叙事并写 `llm.fallback`；
  - LLM 调用移出数据库事务，避免锁住 SQLite/WebSocket；
  - 修复 JSON 浅拷贝导致地图/状态不落库。
- GM 叙事结合角色背景生成；`NarrationGuard` 阻止秘密原文与节点 ID 进入玩家频道。
- 全量 **116 passed**。

## 16. 房间标签、标题、头像与地图详情

- 开放房间标签筛选改为紧凑 chip，与创建房间标签大小一致。
- 创建房间不再选择角色，统一使用预制卡；进入等待区后再换卡/创建角色。
- 生成式标题改为“地点 + 物/形容词”组合，不再拼接“悬疑·调查”。
- 房间侧栏新增角色头像；创建角色支持上传头像，默认使用原生成的福尔摩斯风成熟女性头像。
- 属性面板与创建表单显示英文缩写 + 中文大意（STR 力量 / WIS 感知等）。
- 地图区域可点击查看详情：按当前时间、故事标签与已发现线索实时生成。
- 服务重启并验证：自然标题、开局 200、区域详情正常。
- 全量 **118 passed**。

## 17. 地图分制、DnD 基调与标签折叠

- CoC / 自定义继续使用 zone 地图；DnD 改为 grid 网格占位（12×9，每格 5 尺），导入格式预留。
- `MapView` 增加 `mode/grid`，`MapTokenView` 增加 `x/y`；前端按 mode 渲染。
- DnD 默认故事基调改为英雄奇幻/战斗/魔法，不再默认悬疑；Agent 注入模式背景。
- 邪教标签只允许虚构教团，Prompt 明确不得影射现实组织或提供现实伤害指导。
- 开放房间标签默认单行折叠，提供“展开标签/收起标签”下三角按钮。
- 切换大厅重置搜索与标签筛选，修复 DnD 新建房间后大厅看不到的问题。
- 全量测试见下一节。

## 18. 标签收敛、模式卡与角色幂等

- 邪教标签已从全部模式移除。
- 模式选择卡改为展示默认标签：CoC 宇宙恐怖/黑暗/调查；DnD 奇幻/史诗/战斗；自定义 悬疑/角色驱动/调查。
- 自定义大厅标签从灯塔/雨夜改为默认标签。
- 角色创建/导入增加幂等：同档案 + 同规则 + 同名字 + 完整角色卡一致时返回已有角色。
- 角色库按 `profile_id` 隔离；跨模式角色不互通，跨规则导入被拒。
- 新增 `POST /me/characters/dedupe`，软删除同档案重复角色；已清理真实库 4 个重复“记者”为 1 个。
- 邪教标签从全部模式移除；模式卡与自定义大厅改为默认标签。
- 角色库与等待区改为“头像 + 名称 + 背景小字”的卡片。
- 全量 **123 passed**。

## 19. 下一步

1. 角色库创建/导入/版本迁移 UI；把 `character_revision` 接进编辑流程。
2. 对局档案导出与赛后 10 分钟流程。
3. 完整 SRD 子集与 CoC 技能表分阶段导入内容包。
4. 真实登录 + 三档案绑定；档案级配额与偏好。
5. 房主 DM 双频道、好友、语音、墓地。
6. 跑 10 局评测：完局率、泄露探针、规则用例、成本与延迟。

## 20. 真实 E2E 评测

- 新增 `app/application/eval_service.py`：
  - 三个场景：自定义灯塔、CoC 第十三声钟、DnD 灰石誓约；
  - `InstrumentedLLM` 记录阶段、延迟、token、工具调用与异常；
  - `EvalRunner` 走真实建房 → 开局 → 多轮行动 → 结局，并汇总完局率、回合、耗时、
    token、fallback、秘密/节点/结局泄露、DM 泄露、四态缺失、工具失败、自动推进节点。
- 新增 `scripts/eval_e2e.py`：
  - 每次运行使用独立 SQLite 库 `data/eval/eval_<timestamp>.db`；
  - 支持 `--mock`、`--provider`、`--repeats`、`--scenario`、`--out`；
  - 报告写 JSON + Markdown 到 `data/eval/`（已加入 `.gitignore`）。
- LLM 结果新增 `usage`，`OpenAICompatibleClient` 回传 prompt/completion/total tokens。
- 首轮真实 DeepSeek 评测发现 CoC/DnD 只完成 0%：LLM 执行了检定但漏调 `resolve_node`，
  剧情停在节点中。修复：
  - plan prompt 明确要求处理当前节点时同时规划 `resolve_node`；
  - `GameService` 延迟执行 `resolve_node`，校验节点必须是当前节点且本轮检定与节点匹配；
  - 漏调时由服务端按“匹配检定/战斗”自动结算，避免卡关；
  - 生成式故事的节点推荐技能与 Mock 脚本改用同一张技能表，避免自相矛盾。
- 最终真实 DeepSeek 评测（2 局/场景）：
  - **6/6 完局**，每局 4 回合；
  - 0 泄露、0 fallback、0 工具失败、0 自动推进；
  - 平均 17–20 秒/局，CoC 约 6.5 万 tokens/局、DnD 约 7.2 万 tokens/局。
- 新增 `tests/test_eval_harness.py`，覆盖全场景 Mock 评测、用量采集、LLM 漏调节点兜底、
  提前结算拦截；全量 **127 passed**。

## 21. 检定骰子动画

- `MessageView` 新增 `payload`，`check.resolved` 消息把 `roll / total / state / detail`
  等结构化结果透传给前端。
- 前端新增全屏骰子动画：
  - 骰子从屏幕外飞入，带 3D 旋转、落地弹跳、阴影缩放与滚动点数；
  - DnD 使用 d20，CoC / 自定义用两枚 d10（十位 + 个位）组成 d100；
  - 落地后展示检定详情与成功/失败/大成功/大失败配色；
  - 多检定按队列依次播放，用消息 id 去重，避免轮询重播；
  - WebAudio 合成轻量骰子碰撞声，`prefers-reduced-motion` 下退化为淡入；
  - 进入/切换房间时重置动画状态，历史检定不重播。
- `tests/test_golden_custom_v2.py` 增加骰子 payload 契约断言。
- 修复“连续三次掷出 52”：之前 `.env` 固定 `DICE_SEED=7`，每次检定都从同一随机序列
  重新开始。现在 `DICE_SEED=0` 表示系统随机源，`DiceRng(0)` 不再固定种子；
  测试仍显式用 7 保证可复现。

## 22. 对话滚动、房间笔记本、重复检定与卡关提示

- 对话区改为固定高度独立滚动（`min-height:0` + `overflow-y:auto`），不再随消息无限拉长页面；
  轮询渲染不再调用 `input.focus()`，避免把用户从笔记/旧消息拉回输入框。
- 新消息仅在用户本来接近底部时自动跟随；首次进入房间滚动到底。
- 房间右上角新增“角色 / 笔记本”切换：
  - 笔记本按 `room_id + profile_id` 存 localStorage；
  - 支持手写、删除、清空；
  - 点击任意对话气泡可整段记入笔记，选中文本时不会误触；
  - 与角色面板互斥显示，地图随角色面板隐藏。
- 重复检定拦截：
  - 房间 state 记录每个节点上一次行动、叙事与是否掷过骰；
  - 只有上一轮真的掷过骰，且本轮行动语义相似时，才不掷骰、不推进节点，复述上一次叙事；
  - 相似度用去填充词后的子串比例、`SequenceMatcher` 与字二元组 Jaccard；
  - 纯聊天、无检定行动不会被误拦截。
- 卡关提示：
  - 节点推进时重置计时；否则累计交互轮次；
  - 静默 ≥ `HINT_IDLE_SECONDS`（默认 180 秒）且 `turns_since_progress` ≥ `HINT_TURNS`（默认 3）时，
    追加独立的 `hint.offered` 事件与 `kind=hint` 消息；
  - 叙事末尾带“你可以……也可以……”“你是要……还是……”等明显建议，会被拆成
    `pending_hint`，不进入正文，也不提前暴露给前端；达到阈值后才单独发送；
  - 前端轮询 `GET /rooms/{id}` 也会触发检查，所以玩家纯挂机也能在阈值后收到提示；
  - Prompt 明确禁止把下一步选项/明显答案塞进叙事结尾。
- 当前故事分支：关键节点仍是线性 `links`；部分模组有 2 个 ending 摘要，但
  `resolve_node` 固定取 `endings[0]`，尚未实现真正的多结局分支选择。
- 新增 `tests/test_repeat_and_hints.py`；全量 **130 passed**。
