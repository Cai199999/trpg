# 赛后 10 分钟、墓地与社交反馈

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：规格阶段，尚未开始编码  
> 修订：`01_product_spec.md`、`05_run_sheet_schema.md`、`06_event_schema.md`、`07_room_api.md`、`09_eval_design.md`、`10_character_rubric.md`、`11_models_and_migrations.md`、`12_nodes_difficulty_reconnect.md`

## 0. 结论

- 游戏结束后进入 **10 分钟赛后窗口**：可导出记录、加好友、举报、给 AI/DM 打星和写文字反馈；10 分钟后房间自动关闭。
- 硬核模式**强制永久死亡**，不提供用户开关；撕卡不删除角色，移入**墓地**，记录冒险次数、死亡时间和基本信息。
- 关键节点必须产生不同分支；允许多个节点收敛到同一结局，避免结局爆炸；必要时允许大量结局。
- 重连不设超时；只要房间未关闭，原成员都能按 ID 重连。
- 次要节点全部实时生成；车卡缺口只通过对话引导，不自动改卡、不自动发道具。
- 测试阶段默认放行由独立鉴权层控制，房间逻辑不写绕过。

## 1. 硬核撕卡与墓地

### 1.1 强制永久死亡

- 硬核模式强制启用永久死亡，不提供用户开关，也不存用户偏好。
- 故事/标准模式不永久死亡，用重伤、失能、失去物品或剧情代价。
- 房间创建时仍要提示硬核风险；安全工具可以随时叫停。

### 1.2 死亡条件

同时满足：

1. 房间难度是 `hardcore`；
2. 关键节点失败且无可用替代路径；
3. 后果链明确指向死亡；
4. 玩家有撤退机会但选择继续；
5. 安全工具未叫停。

### 1.3 墓地记录

角色不删除，`character.status` 改为 `dead`，并记录：

| 字段 | 说明 |
| --- | --- |
| `died_at` | 死亡时间 |
| `death_cause` | 死因，来自关键节点与后果 |
| `adventure_count` | 参与过的冒险局数 |
| `graveyard_room_id` | 死亡房间 |
| `graveyard_snapshot_json` | 死亡时的角色卡快照 |

墓地系统：

- `GET /me/graveyard`：列出死亡角色，显示名字、规则、等级、冒险次数、死亡时间、死因。
- `GET /me/graveyard/{character_id}`：查看快照与冒险记录。
- 墓地只有本人可见；没有公开主页、悼念留言、分享链接。
- 死亡是账号级状态，对所有模式生效；死亡角色不能进任何新房间，不能复制为可用角色，不可复活、不可撤回。
- 故事/标准房间也不能使用已死亡角色；故事/标准本身不会产生永久死亡。
- 冒险次数在每次房间结束时累加；死亡时冻结在墓地记录。
- 故事/标准难度不永久死亡；硬核模式强制可能死亡，不提供用户开关。
- 任何难度都不能用“突然暴毙”推进剧情；死亡必须是后果链的自然结果。

## 2. 赛后 10 分钟

### 2.1 状态

`wrapping` → `ended`（10 分钟窗口）→ `closed`（自动销毁）。

- `room.ended_at` 记录结束时间。
- `room.auto_close_at = ended_at + 10 分钟`。
- 后台任务到点把 `status` 改为 `closed`。
- `closed` 后房间不可再进入，不能发言、投票、改卡。

### 2.2 窗口内可做

| 动作 | 说明 |
| --- | --- |
| 导出记录 | 点击直接下载事件时间线、角色快照、run sheet 摘要、结局 |
| 添加好友 | 向同房间玩家发好友申请 |
| 举报 | 针对摆烂、恶意破坏、开挂、辱骂等 |
| 反馈 | 给 AI 或 DM 打 1–5 星并写文字 |
| 查看回放 | 只读时间线 |

窗口结束后：

- 直播房间数据销毁；
- 导出文件、举报、反馈按保留策略留存；
- 事件日志按审计与隐私策略保留或匿名化。

## 3. 举报

### 3.1 分类

| 分类 | 说明 |
| --- | --- |
| `slacking` | 摆烂、挂机、拒绝参与 |
| `malicious` | 恶意破坏、故意团灭、骚扰 |
| `cheating` | 开挂、篡改状态、伪造骰子 |
| `abuse` | 辱骂、歧视、骚扰 |
| `other` | 其他 |

### 3.2 记录

| 字段 | 说明 |
| --- | --- |
| `room_id` | 房间 |
| `reporter_id` | 举报人 |
| `target_id` | 被举报人 |
| `category` | 分类 |
| `text` | 描述 |
| `evidence_event_ids` | 证据事件 ID 列表 |
| `status` | `pending` / `reviewing` / `actioned` / `rejected` |
| `created_at` / `handled_at` | 时间 |

- 举报人只能看到自己的举报状态。
- 证据事件只引用玩家可见或举报人可见的事件；不能把 DM 频道原文交给举报人。
- 审核员不看 DM 频道，只看玩家频道与系统事件。
- 处理动作：警告、禁言、踢出、封禁、留证。

## 4. 反馈与真实评测集

### 4.1 反馈

| 字段 | 说明 |
| --- | --- |
| `room_id` | 房间 |
| `user_id` | 反馈人 |
| `target_type` | `ai_gm` / `dm` |
| `target_id` | AI 实例或 DM 用户 |
| `rating` | 1–5 星 |
| `text` | 文字反馈 |
| `tags` | 如“节奏好”“规则清楚”“出戏” |
| `source` | 固定 `real_session` |
| `model` / `prompt_version` | 当时用的模型与 Prompt 版本 |
| `created_at` | 时间 |

### 4.2 真实评测集

- `source=real_session` 的反馈单独存表，不混入合成评测集。
- 用于人工复盘、模型/ Prompt 对比、质量趋势；是否用于训练需单独同意。
- 文字反馈可能含个人信息，导出与训练前必须脱敏。
- 合成剧本（`09_eval_design.md`）继续用于自动回归；真实反馈用于“真人觉得好不好”。

## 5. 好友

| 字段 | 说明 |
| --- | --- |
| `requester_id` | 发起人 |
| `addressee_id` | 接收人 |
| `status` | `pending` / `accepted` / `declined` / `blocked` |
| `created_at` / `responded_at` | 时间 |

- 赛后窗口内可以直接发申请；对方接受后成为好友。
- 拉黑优先于好友；拉黑后不能发申请、不能邀请。
- 好友系统 MVP 只做申请/接受/拉黑，不做动态、私聊、群组。

## 6. API

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/rooms/{room_id}/post-game` | 成员 | 赛后摘要、剩余时间、可做动作 |
| POST | `/rooms/{room_id}/archive/export` | 成员 | 导出 JSON/PDF；窗口内可用 |
| POST | `/rooms/{room_id}/friend-requests` | 成员 | `{target_user_id}` |
| POST | `/friends/requests/{id}/accept` | 接收人 | 接受 |
| POST | `/friends/requests/{id}/decline` | 接收人 | 拒绝 |
| POST | `/friends/block` | 登录 | `{target_user_id}` |
| POST | `/rooms/{room_id}/reports` | 成员 | `{target_id, category, text, evidence_event_ids}` |
| POST | `/rooms/{room_id}/feedback` | 成员 | `{target_type, target_id, rating, text, tags}` |
| GET | `/me/graveyard` | 登录 | 墓地列表 |
| GET | `/me/graveyard/{character_id}` | 本人 | 墓地详情 |
| POST | `/me/graveyard/{character_id}/visibility` | 本人 | `{visibility}` |

窗口结束后，上述写接口返回 `ROOM_CLOSED`；读接口按保留策略返回归档或 404。

## 7. 数据模型变更

### 7.1 `character` 增加

`status` 增加 `dead`；新增 `died_at`、`death_cause`、`adventure_count`、`graveyard_room_id`、`graveyard_snapshot_json`、`graveyard_visibility`。

### 7.2 新表

| 表 | 作用 |
| --- | --- |
| `friendship` | 好友申请、接受、拒绝 |
| `user_block` | 单向黑名单 |
| `room_invite` | 好友邀请进房 |
| `direct_message` | 基础私聊 |
| `moderation_report` | 举报与处理状态 |
| `session_feedback` | 真实赛后反馈 |
| `session_archive` | 账号对局档案 |

表数量为 **23**：核心 12 + 实现/功能 11。档案、好友、语音与审核细节见 `14_account_archive_social_voice.md`。

### 7.3 迁移

| 版本 | 迁移 |
| --- | --- |
| 0009 | `character` 墓地字段；`room` 赛后关闭字段 |
| 0010 | `friendship`、`moderation_report`、`session_feedback` |
| 0011 | `session_archive`、`user` 同意字段 |
| 0012 | `user_block`、`room_invite`、`direct_message` |

## 8. 与其他文档的修订

| 文档 | 修订 |
| --- | --- |
| 05 run sheet | 关键节点每个至少两个不同分支；允许收敛到同一结局；结局数量不设硬上限 |
| 06 事件 | 增加 `character.died`、`graveyard.entry_created`、`friendship.*`、`report.created`、`feedback.submitted`、`room.closed` |
| 07 房间 API | 增加赛后接口、`closed` 状态、10 分钟自动关闭；重连无超时 |
| 09 评测 | 真实反馈与合成评测分开；反馈带模型/Prompt 版本 |
| 10 rubric | 车卡缺口只引导，不自动改卡/发道具；难度影响引导强度 |
| 11 模型 | 墓地字段、档案/社交表、迁移 0009–0012 |
| 12 节点/难度 | 节点分支与收敛；硬核账号级；重连无超时；次要节点实时生成 |
| 14 账号档案/社交/语音 | 档案 50 条上限、登录同意、审核员权限、语音举报、好友与黑名单 |

## 9. 待确认

- 档案、审核、语音、好友的口径已在 `14_account_archive_social_voice.md` 第 9 节定稿。
- 节点、难度、重连口径已在 `12_nodes_difficulty_reconnect.md` 第 8 节定稿。
