# 项目简报：trpg-agent

> 更新：2026-12-03  
> 状态：三规则平台（CoC / DnD / 自定义）、多人房间、角色 Agent、真实 E2E 评测、骰子动画与房间笔记本已落地；全量 **130 passed**；基线 v1.0 已冻结

## 项目名称与目标

**trpg-agent**：一个 30–60 分钟、2–6 人、房间制的 AI 跑团（TRPG）游戏。目标是可玩、可演示、可上线，同时作为求职作品。

核心目标不是“再做一个 AI 跑团平台”，而是解决当前 AI 跑团的五个工程问题：秘密泄露、世界状态漂移、规则漏执行、裁决不可审计、节奏失控。

## 核心设计

- 规则、骰子、角色状态、时间和地图由代码负责；LLM 只负责叙事与决策建议。
- 事实账本（fact ledger）是唯一真源；事件日志只追加，支持回放、重连、审计。
- 房间制大厅：标签、房间号、官方预设置顶、自建房。
- 主持模式是房主的二选一开关：
  - 不选：房主是普通玩家，AI 是 GM。
  - 选：房主就是 DM，AI 是副驾；仅 DM 模式有 DM 频道和玩家频道。
- 补 AI 投票：达到最低人数且全员准备后，真人投票“补足 / 不补足 / 等待”；房主 1.5 票。
- 默认人数：最低 2、推荐 4、最大 6；AI 最多 2 个（可配置）。
- 规则集：MVP 自研 d100 内核；Phase 2 SRD 5.1 子集；CoC 适配器等授权。
- 新增用户与账号层：身份、偏好、角色库属于用户；房间只持有 `room_character` 快照。
- 账号：访客 + 邮箱/密码起步；Steam OpenID/Steamworks 后置，不需要密码。
- 我的角色：账号级角色库；可新建、导入、复制、归档；赛后保留会生成新版本。

## 技术栈

| 层 | 选型 |
| --- | --- |
| 前端 | 响应式 Web / PWA，原生 HTML/JS/CSS |
| API | Python FastAPI 单体 |
| 游戏引擎 | 自研显式 Agent Loop + 规则引擎 + 事件日志 |
| 存储 | SQLite（MVP）→ MySQL（Phase 2） |
| 实时 | WebSocket / SSE；语音 Phase 2 |
| 后续 | Java BFF（账号/配额/计费/审计）；Kafka 仅在确有异步需求时引入 |

## 预期核心模块

1. 用户与账号服务：登录、访客升级、偏好、角色库。
2. 大厅与房间服务：标签、房间号、预设、成员、房间状态机。
3. GM 运行时：规划、叙事、裁决、双频道、上下文切片。
4. 规则与角色服务：d100 内核、角色卡校验、审批报告。
5. 地图服务：区域图、按玩家可见、场景版本。
6. 事件日志：channel / visibility / author / canon / seq。
7. 内容审核与举报。
8. 评测集：秘密泄露探针、规则用例、完局率、成本与延迟。

## 关键决策

- DM 模式只由房主开启，不做客座 DM 角色分配。
- 仅 DM 模式有两个频道；非 DM 模式只有玩家频道。
- 补 AI 由投票决定；低于最低人数不投票，只等待或取消。
- 房间状态机 8 个状态：lobby、voting、starting、playing、wrapping、ended、paused、cancelled。
- 核心表 12 张 + 实现/功能表 11 张 = 23 张。用户层 7 张：user、user_identity、user_preference、character、character_revision、user_session、email_token；房间层 8 张：room、room_tag、room_member、vote、vote_ballot、room_character、event、scene；系统 1 张：idempotency_key；社交/档案/举报/反馈 7 张：friendship、user_block、room_invite、direct_message、moderation_report、session_feedback、session_archive。
- `character` 是账号级角色库，`room_character` 是房间快照；赛后保留写回库并生成新版本。
- Steam 只作为身份提供方，后置接入；MVP 不阻塞。
- 关键节点开局前确定、对玩家隐藏；生成式剧情图按时长缩放：30 分钟 3–5 个、45 分钟 10–12 个、60 分钟 12–15 个。三套手工预设仍为固定 6 个节点。
- 难度分故事/标准/硬核，创建房间时确定；影响引导、DC、替代路径和撕卡。
- AI 主持时，角色卡审核 = 单卡规则 + 本局场景推荐 + 相关属性建议；缺口由 AI 引导，硬核可能撕卡。
- 房主 DM 模式下，规则集硬校验不适用，角色卡直接由 DM 审核批准；AI 报告仅供参考。
- 房主 DM 掉线 AI 接管；重连按成员 ID 放行，不受迟到加入限制。
- 访客/未验证只能浏览大厅；测试阶段用独立鉴权层开关。
- 事件按房间 `seq` 排序，带场景/节点维度；上下文分层组装。
- 关键节点每个至少两个不同分支，允许多节点收敛到同一结局；结局数量不设硬上限。
- 关键节点之间用故事、事件、线索、NPC 反应和玩家决定软连接，不硬链接；真实跑团讨论热度高的时刻优先作为关键节点。
- 每局按背景和关键节点生成场景推荐值，不做硬校验；只评估本局相关属性，规则集硬校验防极端/特殊。
- 房间 UI：玩家头像、在线/麦克风/听筒状态、AI 默认头像、竖向对话流、迷雾地图、角色四栏（数值/故事/背包/技能）。
- 对话流即导出源；没有移动按钮，地图移动封装为 `move_token` 工具，由 AI 根据行动调用。
- agent 知道全部信息；普通玩家没有隐藏信息、他人背景、节点权限。
- 次要节点 = agent 不知道时询问对应玩家，由玩家做决定。
- 账号创建生成不可变 `public_id`，支持上传头像。
- 用户不直接调 agent；所有交互先过鉴权、路径校验、限流、幂等和审计。
- 地图变更只走 agent 工具层；工具层二次校验。
- MVP 不做大模型微调。
- 硬核模式强制永久死亡，不提供用户开关；死亡进入墓地，记录冒险次数、死亡时间和基本信息，不删除角色。
- 赛后保留 10 分钟：导出、好友、举报、给 AI/DM 打星和文字反馈；10 分钟后房间自动关闭。
- 对局档案永久保存在账号，最多 50 条，点击下载直接返回记录；后台去标识化后用于评测与模型优化。
- 登录必须同意条款与训练用途；不同意不能登录。
- 玩家不能举报 DM 频道；审核员不看 DM 频道，只看玩家频道与系统事件。
- 好友支持搜索、黑名单、添加、邀请、基础私聊；匹配自动避开黑名单用户。
- 墓地仅本人可见，不复活、不撤回。
- 先做文字、区域图、邀请制；语音 UI 隐藏但保留接口；语音默认整局录音，开麦前单独同意。
- 不先做完整 CoC；CoC 是 Chaosium 商标与版权作品。

## 相关文档

- 主规格：[docs/spec/01_product_spec.md](../spec/01_product_spec.md)
- 用户层 schema 与 API：[docs/spec/02_user_account_api.md](../spec/02_user_account_api.md)
- 持久化层与 MySQL 替换：[docs/spec/03_persistence_layer.md](../spec/03_persistence_layer.md)
- MVP 路线与工程化演进：[docs/spec/04_roadmap_and_engineering.md](../spec/04_roadmap_and_engineering.md)
- Run sheet schema：[docs/spec/05_run_sheet_schema.md](../spec/05_run_sheet_schema.md)
- 事件 payload：[docs/spec/06_event_schema.md](../spec/06_event_schema.md)
- 房间 API：[docs/spec/07_room_api.md](../spec/07_room_api.md)
- UI 线框：[docs/spec/08_ui_wireframes.md](../spec/08_ui_wireframes.md)
- 评测设计：[docs/spec/09_eval_design.md](../spec/09_eval_design.md)
- 角色卡 rubric：[docs/spec/10_character_rubric.md](../spec/10_character_rubric.md)
- 模型与迁移：[docs/spec/11_models_and_migrations.md](../spec/11_models_and_migrations.md)
- 节点、难度与重连：[docs/spec/12_nodes_difficulty_reconnect.md](../spec/12_nodes_difficulty_reconnect.md)
- 赛后、墓地与社交：[docs/spec/13_postgame_graveyard_social.md](../spec/13_postgame_graveyard_social.md)
- 账号档案、审核、语音与好友：[docs/spec/14_account_archive_social_voice.md](../spec/14_account_archive_social_voice.md)
- Agent、工具与鉴权层：[docs/spec/15_agent_tool_auth.md](../spec/15_agent_tool_auth.md)
- 工作记录：[2026-12-02_worklog.md](2026-12-02_worklog.md) / [2026-12-03_worklog.md](2026-12-03_worklog.md) / [2026-12-03_rulesets_refactor.md](2026-12-03_rulesets_refactor.md) / [2026-12-03_daily_summary.md](2026-12-03_daily_summary.md)
- 规则系统与内容包：[docs/spec/17_rulesets_and_content_packs.md](../spec/17_rulesets_and_content_packs.md)
- 冻结基线：[docs/spec/baseline/BASELINE_v1_1.md](../spec/baseline/BASELINE_v1_1.md)（v1.0 保留为历史）
- 黄金集：[docs/spec/baseline/golden_set_v1_1.md](../spec/baseline/golden_set_v1_1.md)
- 上下文、幻觉与检索：[docs/spec/16_context_memory_retrieval.md](../spec/16_context_memory_retrieval.md)
- 可视化索引：主规格附录 A
- 原始构想：`IDEA.md`

## 下一步

1. 配置 GitHub SSH key，推送当前分支。
2. DeepSeek 余额恢复后跑 10 局评测：完局率、泄露探针、规则用例、成本与延迟。
3. ~~实现真正的多结局/节点分支选择~~（2026-12-04 已完成：按时长 3–15 节点剧情图、条件/关键词分支、4–6 个结局；预设固定 6 节点）。
4. 角色库编辑与 `character_revision` 接入；对局档案导出与赛后 10 分钟流程。
5. 分阶段扩充 SRD 5.1 子集与 CoC 技能/法术表。
6. 真实登录 + 三档案绑定；档案级配额与偏好。
7. 房主 DM 双频道、好友、语音、墓地。
8. 发布前把对外名称改为中性名（宇宙恐怖 d100 / d20 奇幻）。
