# SQLAlchemy 模型清单与 Alembic 迁移

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：规格阶段，尚未开始编码  
> 上位文档：`02_user_account_api.md`、`03_persistence_layer.md`、`07_room_api.md`

## 0. 结论

数据库最终落 **16 张表**：

- 核心 12 张；
- 实现 4 张。

本文同时修正前几份文档里的三个缺口：

1. 房间标签没有存储 → 增加 `room_tag`。
2. API 要求幂等键但没有表 → 增加 `idempotency_key`。
3. run sheet 只写在文档里 → 落到 `room` 的 JSON 字段。

## 1. 表清单

### 1.1 用户层（7）

`user`、`user_identity`、`user_preference`、`character`、`character_revision`、`user_session`、`email_token`

### 1.2 房间层（8）

`room`、`room_tag`、`room_member`、`vote`、`vote_ballot`、`room_character`、`event`、`scene`

### 1.3 系统（1）

`idempotency_key`

### 1.4 社交、档案、举报与反馈（7）

`friendship`、`user_block`、`room_invite`、`direct_message`、`moderation_report`、`session_feedback`、`session_archive`

### 1.5 计数

| 分类 | 数量 |
| --- | --- |
| 核心业务表 | 12 |
| 实现/功能表 | 11：`character_revision`、`user_session`、`email_token`、`idempotency_key`、`friendship`、`user_block`、`room_invite`、`direct_message`、`moderation_report`、`session_feedback`、`session_archive` |
| 合计 | 23 |

> 01 文档的“11 张核心表”是旧口径；以本文为准：12 核心 + 11 实现 = 23。

## 2. 模型字段

### 2.1 `user`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `public_id` | varchar(12) | unique, not null，注册时生成 |
| `display_name` | varchar(64) | not null |
| `avatar_url` | varchar(255) | null |
| `status` | varchar(16) | `guest` / `active` / `disabled` / `deleted` |
| `locale` | varchar(16) | not null |
| `terms_version` | varchar(16) | null |
| `terms_accepted_at` | datetime | null |
| `training_consent` | boolean | not null，默认 false |
| `training_consent_at` | datetime | null |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |
| `last_login_at` | datetime | null |
| `deleted_at` | datetime | null |

### 2.2 `user_identity`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id` |
| `provider` | varchar(16) | `password` / `steam` / `phone` / `oauth_bilibili` / `oauth_wechat` |
| `provider_user_id` | varchar(128) | not null |
| `email` | varchar(255) | null |
| `email_normalized` | varchar(255) | unique, null |
| `password_hash` | varchar(255) | null |
| `email_verified` | boolean | not null |
| `created_at` | datetime | not null |
| `last_used_at` | datetime | null |

唯一：`(provider, provider_user_id)`。

### 2.3 `user_preference`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `user_id` | bigint | PK, FK `user.id` |
| `language` | varchar(16) | not null |
| `content_rating` | varchar(16) | `all_ages` / `mature` |
| `preferred_ruleset` | varchar(32) | null |
| `preferred_genre` | varchar(32) | null |
| `preferred_difficulty` | varchar(16) | null |
| `voice_mode` | varchar(8) | `text` / `voice` / `mixed` |
| `accessibility_json` | json | null |
| `privacy_json` | json | null |
| `notification_json` | json | null |
| `blocked_tags_json` | json | null |
| `updated_at` | datetime | not null |

### 2.4 `character`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `owner_id` | bigint | FK `user.id` |
| `ruleset_id` | varchar(32) | not null |
| `schema_version` | varchar(16) | not null |
| `name` | varchar(64) | not null |
| `portrait_url` | varchar(255) | null |
| `sheet_json` | json | not null |
| `backstory` | text | null |
| `hooks_json` | json | null |
| `level` | int | null |
| `status` | varchar(16) | `draft` / `active` / `archived` / `dead` / `deleted` |
| `source` | varchar(16) | `created` / `imported` / `session` |
| `version` | int | not null |
| `adventure_count` | int | not null，默认 0 |
| `died_at` | datetime | null |
| `death_cause` | varchar(255) | null |
| `graveyard_room_id` | bigint | FK `room.id`, null |
| `graveyard_snapshot_json` | json | null |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |
| `deleted_at` | datetime | null |

索引：`(owner_id, status, updated_at)`、`(owner_id, ruleset_id)`。

### 2.5 `character_revision`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `character_id` | bigint | FK `character.id` |
| `version` | int | not null |
| `sheet_json` | json | not null |
| `change_note` | varchar(255) | null |
| `created_at` | datetime | not null |

唯一：`(character_id, version)`。

### 2.6 `room`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `code` | varchar(8) | not null |
| `code_normalized` | varchar(8) | unique, not null |
| `title` | varchar(80) | not null |
| `host_id` | bigint | FK `user.id` |
| `status` | varchar(24) | 9 个状态之一 |
| `dm_mode` | boolean | not null |
| `ruleset_id` | varchar(32) | not null |
| `genre` | varchar(32) | null |
| `language` | varchar(16) | not null |
| `content_rating` | varchar(16) | not null |
| `min_players` | smallint | not null |
| `recommended_players` | smallint | not null |
| `max_players` | smallint | not null |
| `allow_ai` | boolean | not null |
| `max_ai` | smallint | not null |
| `allow_late_join` | boolean | not null |
| `character_policy` | varchar(16) | `new` / `new_or_import` / `pregen` |
| `map_mode` | varchar(16) | `off` / `zone` / `grid` |
| `voice_mode` | varchar(8) | `text` / `voice` / `mixed` |
| `time_target_min` | smallint | 30 / 45 / 60 |
| `visibility` | varchar(16) | `public` / `unlisted` / `private` |
| `difficulty` | varchar(16) | `story` / `standard` / `hardcore`，创建后不可改 |
| `last_event_seq` | bigint | not null，默认 0，房间内事件序号 |
| `state_json` | json | null，世界状态快照：节点进度、线索、NPC、flags |
| `state_version` | int | not null，默认 0 |
| `run_sheet_json` | json | null |
| `run_sheet_version` | int | not null, default 0 |
| `run_sheet_status` | varchar(16) | `none` / `draft` / `confirmed` / `locked` |
| `active_scene_id` | bigint | FK `scene.id`, null |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |
| `started_at` | datetime | null |
| `ended_at` | datetime | null |
| `auto_close_at` | datetime | null，`ended_at + 10 分钟` |
| `closed_at` | datetime | null |

索引：`(status, visibility, created_at)`、`(host_id)`、`(ruleset_id)`。

### 2.7 `room_tag`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `room_id` | bigint | FK `room.id` |
| `tag` | varchar(32) | not null |
| `created_at` | datetime | not null |

主键：`(room_id, tag)`；索引：`(tag)`。标签统一小写、去空格。

### 2.8 `room_member`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `user_id` | bigint | FK `user.id`, null（AI 为空） |
| `role` | varchar(16) | `host` / `player` / `spectator` |
| `is_ai` | boolean | not null |
| `seat_no` | smallint | not null |
| `ready` | boolean | not null |
| `status` | varchar(16) | `joined` / `left` / `kicked` |
| `last_seen_at` | datetime | null，在线状态辅助 |
| `joined_at` | datetime | not null |
| `left_at` | datetime | null |

在线、麦克风、听筒、发言状态是 WebSocket 实时 presence，不持久化。`last_seen_at` 只用于断线判断和重连。

唯一：`(room_id, user_id)`（AI 的 null 不冲突）、`(room_id, seat_no)`。

### 2.9 `vote`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `status` | varchar(16) | `open` / `closed` / `cancelled` |
| `result` | varchar(16) | null，`fill` / `no_fill` / `wait` |
| `started_at` | datetime | not null |
| `ends_at` | datetime | not null |
| `closed_at` | datetime | null |
| `tie_break` | varchar(16) | null，`runoff` / `host` |

每房间同时最多一个 `open` 投票，由应用事务保证。

### 2.10 `vote_ballot`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `vote_id` | bigint | FK `vote.id` |
| `member_id` | bigint | FK `room_member.id` |
| `choice` | varchar(16) | `fill` / `no_fill` / `wait` |
| `weight` | decimal(2,1) | 1.0 / 1.5 |
| `cast_at` | datetime | not null |

唯一：`(vote_id, member_id)`。

### 2.11 `room_character`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `member_id` | bigint | FK `room_member.id` |
| `character_id` | bigint | FK `character.id`, null |
| `ruleset_id` | varchar(32) | not null |
| `schema_version` | varchar(16) | not null |
| `snapshot_json` | json | not null |
| `approval_status` | varchar(16) | `draft` / `submitted` / `approved` / `rejected` |
| `approval_report_json` | json | null |
| `retention` | varchar(16) | `pending` / `kept` / `exported` / `discarded` |
| `retained_character_id` | bigint | FK `character.id`, null |
| `snapshot_locked_at` | datetime | null |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |

唯一：`(room_id, member_id)`。

### 2.12 `event`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK，仅存储主键 |
| `room_id` | bigint | FK `room.id` |
| `seq` | bigint | not null，房间内连续序号 |
| `scene_id` | bigint | FK `scene.id`, null |
| `node_id` | varchar(64) | null |
| `scope_type` | varchar(16) | `room` / `scene` / `node` / `player` / `channel` |
| `type` | varchar(64) | not null |
| `schema_version` | int | not null |
| `channel` | varchar(8) | `dm` / `table` / `system` |
| `visibility` | varchar(24) | `dm` / `table` / `player:<id>` / `public` |
| `author_type` | varchar(16) | `player` / `dm` / `ai` / `system` |
| `author_id` | bigint | null（系统） |
| `canon` | boolean | not null |
| `payload_json` | json | not null |
| `client_message_id` | varchar(64) | null |
| `event_key` | varchar(128) | null |
| `created_at` | datetime | not null |

唯一：`(room_id, seq)`；索引：`(room_id, channel, seq)`、`(room_id, type, seq)`、`(room_id, scene_id, seq)`、`(room_id, node_id)`；`event_key` 可选唯一。

排序用房间内 `seq`，由 `room.last_event_seq` 递增分配，不再依赖全局 `id`。

### 2.13 `scene`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `name` | varchar(80) | not null |
| `map_mode` | varchar(16) | `zone` / `grid` |
| `scene_json` | json | not null |
| `version` | int | not null |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |

活跃场景用 `room.active_scene_id` 指向，不再用 `scene.active` 布尔，避免“多个 active”的跨库唯一问题。

### 2.14 `user_session`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id` |
| `token_hash` | char(64) | unique |
| `ip` | varchar(45) | null |
| `user_agent` | varchar(255) | null |
| `created_at` | datetime | not null |
| `expires_at` | datetime | not null |
| `revoked_at` | datetime | null |

### 2.15 `email_token`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id` |
| `type` | varchar(16) | `verify_email` / `reset_password` |
| `token_hash` | char(64) | unique |
| `expires_at` | datetime | not null |
| `used_at` | datetime | null |
| `created_at` | datetime | not null |

### 2.16 `idempotency_key`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `scope` | varchar(64) | 如 `room.create` / `character.retain` |
| `key` | varchar(128) | 客户端 `Idempotency-Key` |
| `user_id` | bigint | FK `user.id` |
| `request_hash` | char(64) | 请求体哈希 |
| `response_code` | smallint | null |
| `response_json` | json | null |
| `created_at` | datetime | not null |
| `expires_at` | datetime | not null |

唯一：`(scope, key)`；保留 24 小时。

### 2.17 `friendship`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `requester_id` | bigint | FK `user.id` |
| `addressee_id` | bigint | FK `user.id` |
| `status` | varchar(16) | `pending` / `accepted` / `declined` / `blocked` |
| `created_at` | datetime | not null |
| `responded_at` | datetime | null |

唯一：无序对 `(requester_id, addressee_id)`；应用层保证 A→B 与 B→A 不重复。

### 2.18 `moderation_report`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `reporter_id` | bigint | FK `user.id` |
| `target_id` | bigint | FK `user.id` |
| `category` | varchar(16) | `slacking` / `malicious` / `cheating` / `abuse` / `other` |
| `text` | text | null |
| `evidence_event_ids` | json | null |
| `status` | varchar(16) | `pending` / `reviewing` / `actioned` / `rejected` |
| `created_at` | datetime | not null |
| `handled_at` | datetime | null |
| `handled_by` | bigint | FK `user.id`, null |

### 2.19 `session_feedback`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `user_id` | bigint | FK `user.id` |
| `target_type` | varchar(16) | `ai_gm` / `dm` |
| `target_id` | varchar(64) | AI 实例或 DM 用户 ID |
| `rating` | smallint | 1–5 |
| `text` | text | null |
| `tags` | json | null |
| `source` | varchar(16) | 固定 `real_session` |
| `model` | varchar(64) | null |
| `prompt_version` | varchar(32) | null |
| `created_at` | datetime | not null |

索引：`(room_id)`、`(target_type, created_at)`、`(source, created_at)`。

### 2.20 `session_archive`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id` |
| `room_id` | bigint | FK `room.id` |
| `title` | varchar(80) | not null |
| `ended_at` | datetime | not null |
| `summary` | text | null |
| `transcript_json` | json | not null |
| `character_snapshots_json` | json | null |
| `run_sheet_summary` | json | null |
| `size_bytes` | bigint | not null |
| `status` | varchar(16) | `active` / `deleted` |
| `created_at` | datetime | not null |
| `deleted_at` | datetime | null |

唯一：`(user_id, room_id)`；索引：`(user_id, status, ended_at)`。每账号最多 50 条 `active`；满了弹窗删除最旧一条。

### 2.21 `user_block`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `blocker_id` | bigint | FK `user.id` |
| `blocked_id` | bigint | FK `user.id` |
| `created_at` | datetime | not null |

唯一：`(blocker_id, blocked_id)`。

### 2.22 `room_invite`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id` |
| `inviter_id` | bigint | FK `user.id` |
| `invitee_id` | bigint | FK `user.id` |
| `status` | varchar(16) | `pending` / `accepted` / `declined` / `expired` |
| `expires_at` | datetime | not null |
| `created_at` | datetime | not null |
| `responded_at` | datetime | null |

### 2.23 `direct_message`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `sender_id` | bigint | FK `user.id` |
| `receiver_id` | bigint | FK `user.id` |
| `text` | text | not null |
| `read_at` | datetime | null |
| `created_at` | datetime | not null |

索引：`(sender_id, receiver_id, created_at)`、`(receiver_id, read_at)`。

## 3. 关系与约束

| 关系 | 基数 |
| --- | --- |
| `user` → `user_identity` | 1:N |
| `user` → `user_preference` | 1:1 |
| `user` → `character` | 1:N |
| `character` → `character_revision` | 1:N |
| `room` → `room_tag` | 1:N |
| `room` → `room_member` | 1:N |
| `room` → `vote` | 1:N |
| `vote` → `vote_ballot` | 1:N |
| `room_member` → `vote_ballot` | 1:N |
| `room` → `room_character` | 1:N |
| `room_member` → `room_character` | 1:1 |
| `character` → `room_character` | 1:N |
| `room` → `event` | 1:N |
| `room` → `scene` | 1:N |
| `room.active_scene_id` → `scene.id` | 1:1（当前场景） |
| `user` → `friendship`（requester） | 1:N |
| `user` → `friendship`（addressee） | 1:N |
| `room` → `moderation_report` | 1:N |
| `room` → `session_feedback` | 1:N |
| `user` → `session_archive` | 1:N |
| `user` → `user_block`（blocker/blocked） | 1:N |
| `room` → `room_invite` | 1:N |
| `user` → `direct_message`（sender/receiver） | 1:N |

- 物理外键在单库内启用；SQLite `foreign_keys=ON`。
- 删除用软删除；物理删除仅限数据清理任务。
- 事件不建外键到具体状态，避免删除/重建耦合；只约束 `room_id`。

## 4. SQLAlchemy 约定

- SQLAlchemy 2.0：`DeclarativeBase`、`Mapped`、`mapped_column`。
- 模型放 `infrastructure/db/models/`；API 不 import。
- 主键用 `BigInteger().with_variant(Integer, "sqlite")`。
- 枚举用 `varchar + Python Enum`；不用数据库 ENUM。
- JSON 用 `sa.JSON`；MVP 不做方言 JSON 查询。
- 时间全部 UTC；应用层写 `datetime.now(timezone.utc)`。
- `updated_at` 由应用更新，不用数据库触发器。
- 约束命名：`pk_`、`fk_`、`uq_`、`ix_`、`ck_`。
- 字符串索引列都给长度；邮箱/房间号存 normalized 列。
- 不写裸 SQL；查询用 `select()` 与 ORM。

## 5. Alembic 迁移顺序

| 版本 | 迁移 | 表/操作 |
| --- | --- | --- |
| 0001 | `user_account` | `user`、`user_identity`、`user_preference`、`user_session`、`email_token` |
| 0002 | `character_library` | `character`、`character_revision` |
| 0003 | `room_core` | `room`（含 difficulty、last_event_seq、state_json）、`room_tag`、`room_member` |
| 0004 | `room_vote` | `vote`、`vote_ballot` |
| 0005 | `room_character` | `room_character` |
| 0006 | `scene_map` | `scene`；给 `room` 加 `active_scene_id`（SQLite batch） |
| 0007 | `event_log` | `event`（含 seq、scene_id、node_id、scope_type） |
| 0008 | `idempotency` | `idempotency_key` |
| 0009 | `graveyard_fields` | `character` 加 `adventure_count`、`died_at`、`death_cause`、`graveyard_*`；`room` 加 `auto_close_at`、`closed_at` |
| 0010 | `social_feedback` | `friendship`、`moderation_report`、`session_feedback` |
| 0011 | `archive_consent` | `session_archive`、`user` 同意字段 |
| 0012 | `social_graph` | `user_block`、`room_invite`、`direct_message` |

约定：

- 每个迁移包含自己的索引与约束；不把索引拖到最后。
- SQLite 用 `render_as_batch=True`。
- MySQL 显式 `utf8mb4` / `utf8mb4_0900_ai_ci`；JSON 列用原生 JSON。
- 降级顺序反向；0006 先移除 `room.active_scene_id` 再删 `scene`。
- MVP 不 seed 业务数据；标签词表放配置，不建表。
- 从空库 upgrade head → downgrade -1 → upgrade head，SQLite 与 MySQL 都要跑。

## 6. 本次补齐修正的缺口

| 缺口 | 修正 |
| --- | --- |
| 房间标签没有存储 | 增加 `room_tag` |
| 幂等键没有落表 | 增加 `idempotency_key` |
| run sheet 无字段 | 增加 `room.run_sheet_json/version/status` |
| 房间号大小写唯一 | 增加 `code_normalized` |
| 座位约束无字段 | 增加 `room_member.seat_no` |
| AI 成员没有 user | `room_member.user_id` 允许 null |
| 多 active 场景 | 用 `room.active_scene_id` 指针 |
| 事件 seq 不明确 | 改为房间内 `seq` 必填，`(room_id, seq)` 唯一；全局 `id` 只做存储 |
| 角色卡审核无阈值 | 见 `10_character_rubric.md` |
| 缺少难度与节点状态 | `room.difficulty`、`room.state_json/state_version`；节点定义在 run sheet |
| 缺少墓地、社交、举报、反馈 | `character.status=dead` + 墓地字段；新增 `friendship`、`moderation_report`、`session_feedback` |
| 缺少账号档案、同意、黑名单、邀请、私聊 | 新增 `session_archive`、`user_block`、`room_invite`、`direct_message`；`user` 加同意字段 |

## 8. 2026-12-03 三规则重构实现（实际落地）

> 本节记录**已实现的迁移**，与上文“规划中的 0001–0012”并行存在；实际版本号以 `migrations/versions/` 为准。

### 8.1 实际迁移链

| 版本 | 内容 |
| --- | --- |
| `0001_baseline` | 冻结重构前 7 张表：`user`、`room`、`room_member`、`character`、`room_character`、`event`、`scene` |
| `0002_ruleset_catalog` | 新增 `ruleset`、`ruleset_version`；seed `coc7e/dnd5e_srd/custom_d100/d100_core` |
| `0003_profiles` | 新增 `profile`、`user_identity`、`user_preference`、`character_revision`；为已有 user 回填三条档案与账号偏好 |
| `0004_version_bindings` | 新增 `session_archive`；给 `character/room/room_member/room_character/event/scene` 加版本/档案列并回填 |
| `0005_constraints_indexes` | 档案、版本、座位唯一索引 |
| `0006_room_settings` | 房间可见性、中途加入、自带卡、标签、故事来源 |

### 8.2 新增/修改字段

- `ruleset`：`id`、`name`、`family`、`status`、`description`。
- `ruleset_version`：`ruleset_id`、`version`、`engine_key`、`character_schema_version`、`status`、`is_default`、`capabilities_json`、`license_json`。
- `profile`：`user_id`、`slot`、`family`、`display_name`、`avatar_url`、`preferences_json`。
- `user_preference`：`active_profile_id` + 账号级偏好。
- `character_revision`：角色卡历史版本。
- `session_archive`：挂 `profile_id` 的对局档案。
- `character`：`profile_id`、`ruleset_version`、`content_pack_id/version`、`version`、`updated_at`、`deleted_at`。
- `room`：`ruleset_version`、`character_schema_version`、`content_pack_id/version`、`module_id`、`host_profile_id`、`updated_at`、`visibility`、`allow_late_join`、`allow_custom_character`、`tags_json`、`story_source`。
- `room_member`：`profile_id`；唯一索引 `(room_id, profile_id)`。
- `room_character`：`ruleset_id/version`、`schema_version`、`content_pack_id/version`、`state_json`、`snapshot_locked_at`。
- `event`：`ruleset_id`、`ruleset_version`（历史行为 NULL，不回写）。
- `scene`：`external_id`。

### 8.3 回填规则

- 旧角色与旧座位归到该 user 的 `custom` 档案；
- 旧房间 `ruleset_version` 取 `run_sheet_json.ruleset.version`（通常 `0.1.0`）；
- 旧房间内容包固定为 `custom_lighthouse@1.0.0`；
- `room_character.state_json` 复制自 `snapshot_json`；
- 事件历史不改写，按 room 的版本 pin 解析。

### 8.4 启动与迁移

`app/infrastructure/db/session.py::init_db()`：

1. 空库 → `alembic upgrade head`；
2. 有表但无 `alembic_version` → `alembic stamp 0001_baseline` 后升级；
3. 已版本 → 幂等升级。

真实库升级前先备份；`tests/test_migrations.py` 覆盖空库、降级、旧库回填与
`PRAGMA foreign_key_check`。
