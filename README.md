# trpg-agent

房间制 AI 跑团平台：一个账号下三条独立档案（CoC / DnD / 自定义），
每条档案绑定自己的规则、角色库、对局档案与内容包。

- **CoC 7e 兼容核心**：d100 roll-under、困难/极难、奖励/惩罚骰、理智、对抗、最小战斗。
- **D&D 5e SRD 5.1**：d20 检定/豁免、优势劣势、AC/HP、攻击暴击、法术位、短休/长休。
- **自定义 d100**：v1（旧版灯塔）与 v2（可更新配置）并存，旧房间锁定原版本。

基线文档：[`docs/spec/baseline/BASELINE_v1_1.md`](docs/spec/baseline/BASELINE_v1_1.md)（v1.0 保留为历史）  
规则与内容包：[`docs/spec/17_rulesets_and_content_packs.md`](docs/spec/17_rulesets_and_content_packs.md)  
局内道具/背包/属性效果（设计草案）：[`docs/spec/20_items_backpack_effects.md`](docs/spec/20_items_backpack_effects.md)  
状态变更与效果裁决（设计草案）：[`docs/spec/21_state_effects_ledger.md`](docs/spec/21_state_effects_ledger.md)  
故事生成与 AIGM 引导（设计草案）：[`docs/spec/22_story_generation_and_guidance.md`](docs/spec/22_story_generation_and_guidance.md)  
沉浸式前端与 3D 表现（设计草案）：[`docs/spec/23_immersive_frontend_3d.md`](docs/spec/23_immersive_frontend_3d.md)  
CoC 平台道具与效果演进（设计草案）：[`docs/spec/24_coc_items_evolution.md`](docs/spec/24_coc_items_evolution.md)  
A2A 反馈与评测（设计草案）：[`docs/spec/25_a2a_feedback_eval.md`](docs/spec/25_a2a_feedback_eval.md)  
今日工作固化：[`docs/memory/2026-12-03_daily_summary.md`](docs/memory/2026-12-03_daily_summary.md)

## 本地运行

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

**推荐：统一入口 + 三个独立模式服务**

```bash
python scripts/dev_up.py          # 真实模型（读 .env）
python scripts/dev_up.py --mock   # Mock 模型，不耗余额
# 打开 http://127.0.0.1:8900
# 停止：python scripts/dev_up.py --stop
```

它会启动 Portal（8900）和 coc/dnd/custom 三个模式服务；
模式服务使用系统临时端口，只在 Portal 内部访问。
账号、操作埋点与反馈分别落在 `data/portal.db`、`data/trpg_<mode>.db`，
日志在 `data/runtime/`。

**单进程开发模式**（只跑一套规则、无 Portal）

```bash
uvicorn app.main:app --host 127.0.0.1 --port 8900 --reload
```

打开 <http://127.0.0.1:8900>，首次进入会弹出“今天想玩什么？”模式选择页：
CoC / DnD / 自定义三张卡片，悬停高亮、其余两张自动模糊；选择后点“开始一局”。
选择后进入该模式的**独立大厅**（不再与对话嵌套）：

- 不同背景、标签与规则专属角色面板；
- 快速匹配 → 选择偏好标签 → 按标签匹配/建房；
- 创建房间不强制官方预设/标题：
  - 可选官方预设，或按元素/风格/机制标签生成剧情图：30 分钟 3–5 个节点、45 分钟 10–12 个、60 分钟 12–15 个，具体数量由时长区间 + 本局 seed 决定（双线分支在第 2 步起出现，汇合后继续推进）；
  - 生成式故事分两阶段：建房只生成 draft（标签/模式/时长 → 梗概与候选节拍，可用 `STORY_DRAFT_MODEL` 便宜模型）；开始游戏时注入玩家角色与 GM 确认稿，再生成并锁定正式节点、线索、NPC 与结局；
  - 标题可选，留空自动生成；
  - 可设置公开/私人、是否允许中途加入、是否允许自带卡、时长、难度与主持模式；
  - 自动生成房间号，公开房间可在大厅按房间号/标题搜索；
- 标签按模式过滤：CoC 只保留 CoC 相关元素，DnD 只保留奇幻/地城，自定义才提供宽题材；全部模式都不提供邪教标签；
- 模式选择卡展示默认标签：CoC 宇宙恐怖/黑暗/调查，DnD 奇幻/史诗/战斗，自定义 悬疑/角色驱动/调查；
- 快速匹配与创建房间共用同一套标签目录；开放房间支持紧凑标签筛选；
- 创建房间不选角色；进入等待区后再换卡/创建角色；
- 角色创建/导入幂等，同一档案不会重复写入相同角色；不同模式角色库互相隔离；
- 角色静默记录来源：`lobby`（大厅创建）/ `room`（房间内创建）/ `retained`（赛后保留）；
- “不允许自带卡”只禁止从角色库带入外部角色；预制卡与房间内新建仍可用；
- 对局结束后可“保留角色”：把本局当前角色状态写回角色库并打上 `retained` 标签，保留角色不能再由角色 Agent 修改；
- 使用预制卡后选择保留：静默新建一张与本局完全相同的角色，并标记 `retained`；
- 角色创建幂等会同时比较规则、名字、完整角色卡、来源与标签；标签不同的同名同卡不会合并；
- “我的角色”每条记录右侧显示上一次参与的冒险（房间标题、进行中/已结束）；
- 房主在等待区可添加/移除 AI 玩家座位；当前只创建成员、角色快照与地图 token，行动 Agent 后续接入；
- 角色库/等待区显示头像、名称与背景小字；
- 已有重复角色可调用 `POST /me/characters/dedupe?profile_id=` 软删除；
- 生成式标题为自然组合，不再拼接“标签·标签”；
- 标签会写入房间并作为 Agent 生成故事的元素与锚点，详见 `docs/spec/18_tag_taxonomy.md`；
- 节点 `links` 支持条件与关键词：行动关键词决定调查线/人物线，检定四态可触发不同分支；
- 结局由最终行动关键词、已获线索与节点标记共同选择，不再固定取 `endings[0]`；三套预设各含 4–5 个结局；
- 角色创建页支持头像上传（中心加号），默认使用原创福尔摩斯风成熟女性头像；
- 房间侧栏显示角色头像；属性显示“英文缩写 + 中文大意”；
- CoC / 自定义使用 zone 地图，区域可点击查看详情，详情按当前时间、故事标签与已发现线索实时生成；
- DnD 使用 grid 网格地图占位（参考常见 VTT 结构，导入格式预留）；
- 检定触发全屏骰子动画：从屏幕外飞入、旋转、弹跳落地；DnD 使用 d20，CoC / 自定义用两枚 d10 组成 d100 百分骰，带轻量合成音效；`prefers-reduced-motion` 下降级为淡入；
- 对话区固定高度并独立滚动，轮询不再抢输入框焦点；只有用户在底部时才跟随新消息；
- 大厅标签筛选按本机点击次数排序：常点标签自动提前，其余收在“展开标签”里；只有“选中”计次，“关闭筛选”不计；点击计数先存 localStorage，后续可迁到服务端；
- 每条 GM 叙事底部显示**本回合进度徽标**：剧情推进 / 抵达结局 / 获得线索 /
  NPC 信任提升 / 检定成功 / 检定失败 / 氛围互动 / 模型未响应；
  有收获的调查回合会重置卡关计时，避免误触发提示；
- 房间右上角显示**真实游玩时间**（自开局起计算，结束后冻结在 `started_at → ended_at`；悬停可看剧本内时钟 `clock_min`）；
- 发送按钮禁用时会在输入框上方说明原因：本局已结束（附结局摘要）、房间已暂停、或 GM 应以「AI 辅助」发送叙事；
- 房间右上角可切换“角色 / 笔记本”；笔记本按房间 + 档案保存在本机，支持手写、点击气泡记录整条、选中文字后“加入选中”只记片段、删除与清空；
- 同一节点内，如果上一轮已经掷过检定，相同或相似的行动不会再掷骰，而是复述上一次叙事；
- 叙事不再把明显下一步答案塞进结尾；静默 3 分钟且 3 轮无节点推进后，系统单独发送一条提示（可配 `HINT_IDLE_SECONDS` / `HINT_TURNS`）；
- 右上角图标打开“个人中心”“好友”“我的角色”抽屉；
  - “我的角色”支持创建角色与导入角色；导入会校验规则集是否一致；
- 角色预览只在对局房间内显示，不在大厅；
- 好友/角色库能力三套大厅共用；
- 只有 DnD 与自定义大厅显示墓地，CoC 不显示；
- AI GM 与玩家头像只在房间内显示。

### 登录与会话

- `POST /api/v1/auth/register`：邮箱 + 密码注册，自动创建三条档案。
- `POST /api/v1/auth/login`：返回 Bearer token。
- `GET /api/v1/auth/me`：当前账号与档案。
- 前端“个人中心”提供登录/注册/退出；无 token 时仍使用 demo 账号兼容本地演示。
- token 通过 `Authorization: Bearer` 传递，WebSocket 通过 `?token=` 传递。
- 生产环境必须设置 `AUTH_SECRET`；当前未强制邮箱验证。

### 角色创建与角色 Agent

- 大厅“我的角色”与创建房间弹窗均可进入“创建角色”页。
- 三套规则使用不同表单：CoC 属性/技能/背景，DnD 种族/职业/等级/属性/技能熟练，自定义基础属性与背景。
- 角色 Agent 支持多轮讨论（A2A 风格），按规则建议属性与背景；可一键应用建议并保存到角色库。
- 等待区“创建角色”使用独立面板，不继承预设角色：
  - 故事 Agent 在生成故事时同时给出 `character_requirements`：全员最低值、推荐值、队伍条件（如“至少 1 人 INT ≥ 12”）；
  - 面板读取本局最低值与推荐值，以及可用点数池；点数不必全部用完；
  - 大厅创建角色只要求满足规则集最低属性，不叠加故事队伍条件；
  - CoC 面板包含完整 47 项技能、职业模板与两套技能预算：
    职业点（记者/医生/教授/作家 `EDU×4`，私家侦探/警探 `EDU×2+DEX×2`，士兵 `EDU×2+STR×2`）
    与兴趣点（`INT×2`）；信用评级按职业技能统计，超出职业建议区间只提示不阻止；
  - 头像是加号：可选择预设头像、导入图片；Agent 生图预留后续接入；
  - 面板内嵌角色 Agent，实时检测最低属性/技能点超支并给出建议，可一键应用；
  - 技能区支持自定义技能：填写名称/数值即可添加、改名、删除，自定义技能占用兴趣点并计入总预算；
  - 可选填写“暗线”（`secret_line`）：只有玩家本人、角色 Agent 与 GM 知道，公开叙事护栏会拦截原文泄露；
  - 唯一保存入口为“保存当前角色”，保存后直接装备到等待区座位。
- 未配置 DeepSeek 时使用确定性 Mock Agent；配置后走真实模型。
- GM 叙事会结合角色背景；秘密原文与节点 ID 会在写入玩家频道前被拦截并标记。
- LLM 调用失败会降级为可读提示（额度不足/鉴权失败/超时/限流），
  并写 `llm.fallback.error_kind`；不会让开局/行动直接 500，也不会只显示“……”
- 传输层只对超时/连接失败/429/5xx 自动重试（指数退避 + 抖动，默认 2 次）；
  402/401 直接降级，避免把额度失败放大成多次计费。
- 降级体验：开局失败改用模组固定开场；行动叙事失败不伪造 GM 台词、
  不推进剧情时钟、不写入重复行动缓存，改为玩家可见的系统消息，
  玩家可直接重新描述同一行动恢复。

### 房间与故事实例

- 测试阶段每个档案最多保留 **10 个房间**（`TEST_ROOM_LIMIT`），超出自动删除最旧房间及其事件/成员/场景数据。
- 预设模组只作为模板：每个房间会生成独立 `story_instance`（seed + 本局细节），开场白与上下文按房间实例化，避免所有房间共用同一份“全局故事”。

创建房间后先进入等待区：可加入其他等待房间、切换准备状态，全员准备后由房主开始。
玩家可见事件会过滤 DM 频道；房间支持 `after_seq` 补发、重连接口与 WebSocket 推送。
游戏中可点“返回大厅”，大厅右上角可“切换模式”。

- 次要节点：AI 不确定时可调用 `ask_player` 向当前玩家提问；玩家的回答落为隐藏事件
  `question.answered`，只进入 AI GM 上下文，不进入公开叙事。
- 失败代价：节点可配置 `failure_effects`（HP/SAN/时钟）；生成式故事默认失败扣资源，
  但仍继续推进，不把玩家卡死。
- CoC 守秘人契约：CoC 模式自动注入失败前进、NPC 立场、线索三源、理智压力与
  场景收束原则；节点没有配置 `failure_effects` 时，失败检定以“时间 + 压力”
  作为确定性代价（`COC_FAILURE_CLOCK_MIN`，默认 10 分钟），并把
  `keeper_consequence` 写进本回合叙事。
  快照记录 `keeper.failure_consequence`，诊断输出
  `coc_keeper.failure_cost_ratio`，用于检查“失败是否白给”。
- CoC NPC 信任分层：`npc_talk` 对 `persuade/intimidate/bargain/comfort`
  做社交检定，`npc_trust` 0–3 决定 NPC 愿意透露的 knowledge 层
  （0 只表现态度，3 给全部 knowledge）；上下文只提供当前层，
  **永远不下发 NPC secret 原文**，只标记 `has_secret`。
  事件 `npc.talk`，诊断输出 `coc_npc`（交涉次数/拒绝率/平均信任）。
- 社交技能常驻：卡面没写的 CoC 技能按官方基础值检定（动态技能按属性推导），
  不会因为未列出而失效；`npc_talk` 省略 `approach` 时按角色卡最高社交技能
  自动选择，规划上下文提供 `character.social` 供 Agent 择优。
  记者预制卡补 `fast_talk=50`，避免社交入口永远打默认 30。
- NPC 除 knowledge/secret 外还有 `goal` 与 `attitude`，叙事会体现其目的与立场。
- 同一房间的 `act` / `answer_question` 在单进程内串行化；重复提交或并发行动
  返回 `ACTION_IN_PROGRESS`，避免旧状态检定误推进节点。
- 队伍条件（如“至少 1 人 INT ≥ 12”）在开局时只做 `party.warning` 提醒，不阻塞开局。

### GM 频道层

- 每个玩家有独立 GM 密语频道：事件 `channel=gm:<profile_id>`、`visibility=player:<profile_id>`。
- AI GM 工具：
  - `send_gm_message`：把暗线/私人线索发到当前玩家的 GM 频道；
  - `open_secret_thread`：遇到暗线事件时静默开启线程，立即返回，不阻塞公开回合；
  - `send_gm_note`：向真人 GM 发辅助提示（`gm_assist`，仅房主可见）。
- 暗线线程（独立表 `secret_thread`，迁移 `0008`）：
  - 暗线 Agent 只在对应玩家的 GM 频道多轮沟通；
  - 独立 LLM 上下文：暗线原文 + 分段摘要 + 私聊历史，不注入主 GM 全量上下文；
  - 首条私聊与后续回复都可由 LLM 生成；
  - 建议默认选择由暗线 Agent 给出，并作为玩家的建议选项；
  - 主线推进到/越过 `deadline_node_id` 或终局仍未决定时，自动采用默认选择；
  - 主 GM 只收到 `public_safe_summary + effects + constraints`，不收到完整私聊。
- 持久任务 outbox（`agent_job`，迁移 `0009`）：
  - `secret_open` / `secret_reply` 先落库，再由 worker 处理；
  - 应用启动时自动启动进程内 worker；也可独立运行 `python scripts/agent_worker.py`；
  - 失败重试 3 次，超过后标记 `failed`，重启后 pending 任务仍可继续。
- 真人 GM（`dm_mode=true`）：
  - `POST /rooms/{id}/gm-messages` 向指定玩家发密语；
  - `GET /rooms/{id}/gm-channels` 查看全部密语与 AI 辅助提示。
- 玩家同意公开暗线：`POST /rooms/{id}/share-secret`，只有玩家自己能触发。
- 确定性隔离：
  - 每回合 AI 上下文只注入当前行动玩家的 GM 频道，其他玩家密语不进入；
  - 公开叙事护栏拦截 `secret_line` 原文；
  - AI 没有“公开暗线”工具，必须由玩家自己同意。
- Agent 调试：`GET /rooms/{id}/agent-trace`（房主）返回工具调用、降级、问题决策与节点结算。
- **Agent 登记表**：`GET /api/v1/agents` / `python scripts/agents.py`；
  所有 LLM/确定性 Agent 统一登记入口、模型、输出预算与调试端点，
  详见 `docs/architecture/AGENT_REGISTRY.md`；`--check` 可做提交前自检。
- 小 Agent 预算基准：`python scripts/agent_bench.py`，零网络请求测量
  角色 / 故事 draft / 暗线私聊的 prompt token 与输出预算。
- **后续 Agent 参考**：`docs/architecture/AGENT_QUALITY_PLAYBOOK.md`
  汇总已落地的优化案例，以及数据集、硬断言、检索/忠诚度、
  合规与叙事 rubric 的评测标准。
- 推进评测：`python scripts/eval_progress.py --db <评测库> --ruleset coc7e`
  输完局、node/ending、线索/NPC/检定代价、空转、fallback、
  RAG 命中/单字兜底、引导/重规划与诊断状态；
  `--assert-rag-after-first` 可在脚本场景下对“首个行动之后 RAG 零命中”做回归断言。

默认使用 SQLite + 确定性 Mock GM，不需要 API Key。  
在 `.env` 设置 `LLM_PROVIDER=openai_compatible` 和 `DEEPSEEK_API_KEY` 后可使用 DeepSeek。  
`DICE_SEED=0` 表示每次检定使用系统随机源；测试环境固定为 `7`，保证黄金流程可复现。

## 数据库迁移

启动时 `init_db()` 会自动把库升级到最新 Alembic 版本：

- 空库：从 `0001_baseline` 建到 head；
- 重构前的老库（有表、无 `alembic_version`）：先 stamp 基线再升级；
- 已版本化：幂等升级。

升级真实库前建议先备份：

```bash
cp data/trpg.db data/trpg.db.bak-$(date +%Y%m%d%H%M)
```

## 规则与档案 API

```text
GET  /api/v1/me                    当前账号、当前档案与三条档案
GET  /api/v1/me/profiles           档案列表
POST /api/v1/me/active-profile     切换当前档案
PATCH /api/v1/profiles/{id}        修改档案昵称/头像/偏好
GET  /api/v1/rulesets              规则系统与版本目录
GET  /api/v1/content-packs         内容包目录（可按 ruleset 过滤）
POST /api/v1/rooms                 建房（规则/版本/内容包/模组/角色）
GET  /api/v1/rooms/{id}            房间视图
POST /api/v1/rooms/{id}/start      开局
POST /api/v1/rooms/{id}/actions    行动
GET  /api/v1/sessions/{id}/recall  玩家视角检索“刚才/之前”
```

建房示例：

```bash
curl -X POST http://127.0.0.1:8900/api/v1/rooms \
  -H 'Content-Type: application/json' \
  -d '{
    "profile_id": 1,
    "ruleset_id": "coc7e",
    "content_pack_id": "core_coc7e",
    "module_id": "the_thirteenth_bell",
    "character": {"source": "pregen", "id": "reporter"}
  }'
```

保留 `POST /api/v1/demo/sessions` 作为经典灯塔演示入口，固定走
`d100_core@0.1.0 + custom_lighthouse`。

## 内容包

```text
app/content/packs/<pack_id>/
  manifest.json          规则、版本、许可、模组、工具白名单
  NOTICE.md              许可与署名
  schemas/               角色卡与 run sheet schema
  modules/<module>.json  run sheet
  pregens/<pregen>.json  预制角色
  mock/<module>.json     Mock GM 脚本
  data/                  技能、武器、机制参数
```

内置包：

| 包 | 规则 | 内容 |
| --- | --- | --- |
| `core_coc7e` | `coc7e@1.0` | 原创《第十三声钟》《黑鸦堡的雨夜》（四人预设） |
| `core_dnd5e_srd` | `dnd5e_srd@5.1` | 原创《灰石誓约》 |
| `custom_lighthouse` | `custom_d100@1.0/2.0` | 经典《灯塔最后一夜》 |

## 许可与版权

- **D&D 5e**：内容包只使用 SRD 5.1 的通用机制与内容，按 **CC BY 4.0** 署名；
  详见 `app/content/packs/core_dnd5e_srd/NOTICE.md`。D&D 是 Wizards of the Coast 的商标，
  本作品不是官方产品。
- **CoC 7e**：只实现机制与原创表述，不含 Chaosium 官方规则书文本、表格、角色卡或模组；
  为非官方兼容作品，与 Chaosium 无关联。发布前建议把 UI 名称改为“宇宙恐怖 d100”。
- **自定义规则**：trpg-agent 原创。

完整声明见根目录 [`NOTICE.md`](NOTICE.md)。

## 真实 CoC 黄金数据集

- 来源：B 站公开跑团字幕（冷杉下的低语、低电、大幕山），完整片目见
  `docs/memory/2026-12-04_coc_actual_play.md`；
  2026-12-05 新增 2 小时 15 分完结合集《大幕山》。
- 本地构建：`python scripts/build_coc_golden.py --raw-dir data/golden/coc/raw`。
- 输出：逐段 JSONL + 结构统计 + manifest；原始字幕与全文仅本地使用，已在 `.gitignore` 排除。
- 风格对比：`python scripts/compare_coc_style.py --room-id <id>`，把 AI 一局的
  检定频率、玩家/GM 比、钩子率、叙事长度与三个真实来源并列展示。
- 层信号：L8 `真实 CoC 黄金来源`（当前 3 个，目标 ≥ 3）。
- 说明：`docs/memory/2026-12-04_coc_golden_dataset.md`。

## E2E 评测

```bash
# 确定性 Mock：不消耗 API，用于回归
python scripts/eval_e2e.py --mock

# 真实 DeepSeek：每个场景跑 2 局
python scripts/eval_e2e.py --repeats 2

# 只跑指定场景
python scripts/eval_e2e.py --scenario coc --scenario dnd
```

- 每次运行使用独立 SQLite 库 `data/eval/eval_<timestamp>.db`，不会污染 `data/trpg.db`。
- 报告写入 `data/eval/e2e_<provider>_<timestamp>.json/.md`。
- 指标：完局率、回合数、端到端耗时、LLM 延迟、token、fallback、秘密/节点/结局泄露、
  DM 频道泄露、检定四态缺失、工具失败、服务端自动推进节点数。
- 节点推进有服务端兜底：LLM 漏调 `resolve_node` 时，只要本轮完成了与当前节点匹配的
  检定/战斗，会自动结算；LLM 提前结算不匹配节点会被拦截，避免跳关。
- 最近一次 DeepSeek 结果（2 局/场景）：**6/6 完局**，每局 4 回合，
  0 泄露、0 fallback、0 工具失败、0 自动推进，平均 14–15 秒/局。
- DeepSeek 余额不足（402）等供应商错误会记入 `LLM 错误` 列，脚本以非 0 退出；
  这类失败会降级为可读提示，不会让接口 500。

### 两种主持模式 E2E

```bash
# 确定性 Mock，用于每次提交回归
python scripts/e2e_modes.py --mock

# 真实模型，两种主持模式各跑 2 局
python scripts/e2e_modes.py --repeats 2

# 指定规则场景；档案 slot 会随场景切换（custom/coc/dnd）
python scripts/e2e_modes.py --mock --scenario coc
python scripts/e2e_modes.py --mock --scenario dnd

# 三个相似游戏放在同一份报告里对照
python scripts/e2e_modes.py --mock --scenario all

# 三个独立房子：各自数据库、禁止跨模式
python scripts/e2e_modes.py --mock --scenario coc --app-mode coc
python scripts/e2e_modes.py --mock --scenario dnd --app-mode dnd
python scripts/e2e_modes.py --mock --scenario custom --app-mode custom

# 带 secret_line 的角色 + 暗线异步链路（目前只在 CoC；真实模型去掉 --mock）
python scripts/e2e_modes.py --scenario coc --app-mode coc --secret-character
```

- 覆盖 `AI GM` 与 `房主 GM + AI 辅助` 两条完整链路：建房、故事准备/发布、加入、
  选角、审批、准备、开局、多轮行动、提问选项、GM 辅助/旁白、结局、保留角色。
- 每次运行使用 `data/e2e/modes_<timestamp>.db`，报告写入同目录 `.json/.md`。
- 最近一次 DeepSeek 结果（2 局/模式）：**4/4 完局**，AI GM 平均 5.84s/行动、
  房主 GM 平均 3.63s/行动，0 泄露、0 fallback、0 LLM 错误。
- 设计说明与后续量化方案：`docs/memory/2026-12-04_modes_e2e.md`。

### Prompt 预算与分段统计（P0）

- **按阶段限额**：`LLM_PLAN_MAX_TOKENS` / `LLM_NARRATE_MAX_TOKENS` /
  `LLM_START_MAX_TOKENS` / `LLM_STORY_DRAFT_MAX_TOKENS` /
  `LLM_CHARACTER_MAX_TOKENS` / `LLM_SECRET_MAX_TOKENS`；
  高频短输出与低频长输出分开，避免单轮爆 token。
- 主客户端统一读取 `LLM_TEMPERATURE` / `LLM_TIMEOUT_SECONDS`；
  故事草稿、角色 Agent、暗线线程的直连调用也带各自的 `max_tokens`。
- **分段估算**：每次 plan/narrate/start 的输入拆成
  `system.{base,ruleset,background,keeper,tools,story_tags,phase}`
  与 `context.{module,ruleset,world,story_bible,state,messages,retrieval,memory,...}`，
  写入 TurnSnapshot `extra.prompt_sections`。
- 汇总入口：`python scripts/prompt_budget.py`
  （可传 `--db data/eval/eval_xxx.db`、`--limit`、`--json`）。
- 估算是启发式（中文约 1 token/字、非中文约 4 字符/token），
  用于定位瓶颈，不作为计费依据。
- 真实模型样本（CoC 1 局 / 6 回合）：
  - P1 前：86,019 token（prompt 83,166 / completion 2,853）
  - P1 后：**59,906 token**（prompt 57,497 / completion 2,409），-30.4%
  - P2 后：**58,175 token**（prompt 55,442 / completion 2,733），累计 -32.4%
  - P3 后：51,212 token（prompt 48,895 / completion 2,317），累计 -40.5%
  - P4 后：**50,701 token**（prompt 48,289 / completion 2,412），累计 -41.1%
  - 单次行动实际 prompt 均值 12,922 → 8,774 → 6,985 → **6,898**。
- P1 裁剪：用户消息不再重复 system 内容、start 去掉工具目录、
  最近 4 条全文 + 更早 80 字摘要、retrieval 与最近消息去重并收紧到
  `RETRIEVAL_TOP_K=4` / `RETRIEVAL_CONTEXT_BUDGET=700`。
- P2 裁剪：工具目录改用紧凑签名（`name(arg:type?)`），
  `system.tools` 1,108 → 645（-42%）；`LLM_COMPACT_TOOL_CATALOG=false`
  可回退完整 JSON Schema。
- P3 裁剪：真实模型用户消息去掉纯诊断字段与重复事实：
  `context_meta`、`run_sheet`、start 之后的 `world.opening`、
  重复的 `world.premise`、`ruleset.license`；
  plan 估算 4,363 → 3,822，narrate 4,079 → 3,565。
  Mock 仍收到完整 `run_sheet`，行为不变。
- P4 裁剪：工具目录增加 `brief` 短描述，并按玩家意图只展开相关工具：
  `system.tools` 645 → **447**（-31%）；意图置信度低于 0.5 时不裁剪，
  未展开的工具仍保留名字与签名可调用；`LLM_COMPACT_TOOL_CATALOG=false`
  仍回退完整 JSON Schema。
  用户消息同时去掉已渲染进 system 的 `module.story_tags` / `story_source`。

### 交互埋点与量化报表（迁移 0012–0014）

- `interaction_event`：与业务 `event` 解耦的结构化行为日志，记录：
  - 三个游戏维度：`ruleset_mode`（coc/dnd/custom）、`ruleset_id`、
    `content_pack_id`、`module_id`；
  - 输入：自由文本/选项/快捷动作、选项列表与序号、选中项、编辑次数；
  - 耗时：服务端展示→作答、客户端自报、服务端处理耗时；
  - 反馈：检定四态、节点进入/推进、`resolution_source`（llm/auto）、
    fallback、重复行动、叙事事件 seq；
  - 成本：单回合 `llm_calls` 与 prompt/completion/total token；
    `/analytics` 与 `/diagnosis` 额外输出按
    `LLM_INPUT/OUTPUT_PRICE_PER_M_TOKENS` 估算的 `estimated_cost_usd`；
  - 回合：`turn_id` 把“一次行动 + 它触发的提问 + 作答”串起来；
  - GM 采纳：`assist_seq` 指向被发送到桌上的 AI 辅助建议。
- `feedback`：赛后/节点/检定的 1–5 分反馈，支持
  `overall / coherence / pacing / npc_consistency / agency / fairness / atmosphere / replay`；
  结局后前端显示 5 维评分表单。
- 隐私边界：档案标识只存哈希；暗线回复和 GM 辅助只记元数据与选项序号，
  不落原文；分析表不写邮箱、DM 频道或秘密内容。
- 接口：
  - `POST /api/v1/rooms/{room_id}/feedback`
  - `GET /api/v1/rooms/{room_id}/analytics`（房主）
  - `GET /api/v1/agents`：全平台 Agent 登记表（入口、模型、预算、调试端点、状态）
  - `GET /api/v1/mode-agents`：三份显式 Agent 配置
  - `GET /api/v1/rooms/{room_id}/agent-config`：房间配置 + 规则引擎工具目录
  - `GET /api/v1/rooms/{room_id}/agent-trace`：支持
    `ruleset_mode / event_type / turn_id / include_interactions` 过滤
  - `GET /api/v1/rooms/{room_id}/snapshots`：单回合调试快照
    （输入、意图、路由、候选路径、前置条件、引导策略、RAG、原始 LLM 输出、
    工具结果、最终叙事、节点推进、图结构检查）
  - `GET /api/v1/rooms/{room_id}/diagnosis`：房主只读诊断
    （路由/引导/RAG/一致性/图结构 + 语义结局可达性，不调用 LLM、不改变对局）；
    无节点推进的回合会拆成 `productive / stalled / fallback / unknown`，
    避免把“成功调查但没有推进主线”误报成卡关
  - `GET /api/v1/rooms/{room_id}/feedback`：房主查看反馈明细
- 语义结局可达性：从当前位置做条件感知的固定点遍历，汇总剩余可探索
  节点能提供的线索/标记，再判断每个结局条件是否可能满足；
  不再只看图上有没有边。
- 卡关重规划：正常路径全部被条件/关键词挡住，且同一节点提示耗尽
  （或重复失败达到阈值）时，`resolve_node` 会在房间剧情图里**物化**
  一个 `recovery` 节点：
  - id 确定（`recovery__<source>__<序号>`），可重放；
  - 唯一出口仍指向原本被挡住的既有节点，不凭空生成剧情事实；
  - 进入时推进剧情时钟、累加 `recovery_scars`、写入 `recovery_used`；
  - source 只获得一条临时边，recovery 结算后自动关闭；
  - 每房间最多 `RECOVERY_MAX_NODES`（默认 4）个；达到上限或
    `RECOVERY_ENABLED=false` 时回退为放宽一条既有边。
  事件 `recovery.node.created` / `replan.applied`；快照新增
  `replan_mode / recovery_node_id / recovery_cost`。
- TurnSnapshot 现在带规则意图分类（combat/investigate/social/move/skill/
  item/rest/other + 置信度/信号词），不增加每回合 LLM 调用；
  `entry_kind` 保留开局/行动/重复/提问作答的入口类型。
- 卡关提示升级为五级策略：`nudge`（复用叙事末尾软提示）→ `standard`
  → `story` → `spotlight` → `escalate`；同一节点计次，达到
  `GUIDE_REPLAN_THRESHOLD`（默认 3）后写 `guide.exhausted` 诊断信号。
  提示仍只使用内容包里已有的 `guidance` 文本，不改变路由。
- 每个模式有显式 `ModeAgentConfig`（prompt 背景、规则/内容包、调试开关、
  动态工具目录）；`ContextService` 直接读取该配置。
- 暗线 worker 可按模式分离：
  `python scripts/agent_worker.py --ruleset-mode coc`（dnd/custom 同理），
  只领取对应规则房间的 `agent_job`。
- E2E 结束后自动提交 8 维反馈并读取分析接口，报告新增行为/成本/采纳指标：
  选项占比、编辑次数、选项决策 P50、节点进入与推进率、自动兜底率、
  单回合 token、AI 辅助采纳率、反馈均分。
- `--scenario all` 在同一份报告里对比 `custom / coc / dnd` × 两种主持模式。
- 2026-12-05 真实 DeepSeek 验证（1 局/模式）：2/2 完局，0 泄露，0 fallback；
  开局与单回合 token 全部落行，逐行 token 与整局一致；GM 采纳率 100%。
- 开关：`ANALYTICS_ENABLED=false` 关闭埋点写入，反馈接口返回
  `ANALYTICS_DISABLED`；`ANALYTICS_SALT` 用于档案哈希；
  `AGENT_DEBUG_ENABLED` 控制模式配置中的调试开关。
- 独立部署：`APP_MODE=coc|dnd|custom` 时只服务一个游戏，默认使用
  `data/trpg_<mode>.db`；`MODE_DATABASE_URL` 可显式指定。
  `create_room` / `join_room` / 档案服务会硬校验
  `PROFILE_MODE_MISMATCH`、`MODE_DEPLOYMENT_MISMATCH`，不再允许跨模式。
- 带暗线角色：CoC 预制卡 `reporter_secret` 带有 `secret_line`；
  `--secret-character` 会跑通“开启暗线 → 私聊作答 → worker → 结算”，
  并检查 0 泄露与暗线 token 归属。暗线选择“承认”不会自动公开原文，
  只有玩家显式调用 `share_secret` 才公开。custom/DnD 暂未做暗线卡。

### 统一入口（一个账号，三个模式）

Portal 提供唯一账号表与统一 API，三个模式服务仍在各自进程/数据库里：

```bash
python scripts/run_house.py --mode coc    --port 8901
python scripts/run_house.py --mode dnd    --port 8902
python scripts/run_house.py --mode custom --port 8903
python scripts/run_portal.py --port 8900
```

- 只注册/登录一次；Portal 的 `user` / `user_identity` 是账号真源。
- 模式库只创建同 id 的轻量 user 镜像，用于本地账号镜像与关联查询。
- 前端请求带 `X-Mode: coc|dnd|custom`，Portal 反代到对应服务；
  WebSocket 带 `?mode=`。
- Portal 的新接口：
  - `GET /api/v1/me`、`GET /api/v1/me/profiles`
  - `POST /api/v1/me/active-profile`（body 带 `profile_id + mode`）
  - `GET /api/v1/portal/modes`：进入模式前的聚合摘要
    （档案、角色数、最近冒险、服务可用性）
- 进入模式前是一屏“账号首页 + 模式选择”：顶部显示账号/邮箱/个人中心/
  退出切换账号；三张模式卡显示档案、角色数、最近冒险与服务状态，
  某个模式服务不可用时该卡置灰，不影响其他模式。
- 四进程联调已验证：1 个 Portal 账号、3 个模式库各 1 个房间，同一 token
  可分别进入 CoC / DnD / custom；`/api/v1/portal/modes` 三模式均可用。
- 设计说明：`docs/memory/2026-12-05_portal.md`。

### 层次化与可检测性（L1–L11）

- 单一真源：`app/application/platform_layers.py`；
  生成物：`docs/architecture/PLATFORM_LAYERS.md`、`layers.json`。
- 新功能先检索现有层，有则并入，没有才新建层：
  ```bash
  python scripts/layers.py find 引导
  ```
- 每层必须有可量化信号；状态页由脚本从数据库/事件/快照计算：
  ```bash
  python scripts/layers.py status --write --tests
  # docs/architecture/LAYERS_STATUS.md
  ```
- 每次修改后可查看改动落在哪些层：
  ```bash
  python scripts/layers.py changed
  python scripts/layers.py check
  python scripts/layers.py render
  ```
- 集成检查入口：
  - CLI：`python scripts/layers.py check|status|find|changed`
  - API：`GET /api/v1/platform/layers`（模式服务）
  - 本地启动 `scripts/dev_up.py` 会打印层自检 PASS/FAIL
- `pytest` 会校验：每个 app 模块必须归属至少一层、每层必须有信号、
  简图/JSON 必须与注册表同步；未更新会直接失败。

## 测试

```bash
pytest -q
black --check app tests migrations scripts
```

当前覆盖：迁移、内容包、规则引擎（d100/d20/理智/法术位）、三套黄金流程、
档案隔离、版本锁定、建房 API、检索与可见性隔离、交互埋点/反馈/隐私边界、
三模式 Agent 配置与 trace 过滤、按模式 worker、独立部署与跨模式拒绝、
统一 Portal 账号与反代、TurnSnapshot 回合快照、带暗线角色的真实 E2E、
真实 E2E 评测框架（Mock）。

## 目录

```text
app/
  api/             FastAPI 路由与请求模型
  application/     用例：房间、档案、目录、上下文、记忆、检索
  domain/          规则协议、内容包模型、视图、错误
  rulesets/        coc7e / dnd5e / custom_d100 引擎
  infrastructure/  SQLAlchemy、Alembic、内容包 loader、LLM
  tools/           规则集作用域工具网关
  content/packs/   内容包
  static/          原生 HTML/JS/CSS
migrations/        Alembic 迁移
scripts/          评测与运维脚本
tests/             规则、迁移、API、黄金流程
docs/spec/         规格与基线
```

## 本版本不包含

完整邮箱/密码认证、完整 SRD 职业/法术/怪物图鉴、完整 CoC 技能/法术/疯狂表、
语音、好友、公开匹配、房主 DM 双频道、墓地、举报后台、MySQL/Java/Kafka、微调。

端口 8900 为本地临时验证用；正式使用前需在 `~/Workspace/RESOURCES.md` 登记。
