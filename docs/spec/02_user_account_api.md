# 用户层 Schema 与 API 契约

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：规格阶段，尚未开始编码  
> 上位文档：`01_product_spec.md`  
> 账号档案、社交与语音审核：`14_account_archive_social_voice.md`

## 0. 范围与原则

本文覆盖用户与账号层的实现细节：登录、访客升级、偏好、角色库、角色快照、删除与导出，以及对应的 HTTP API。

原则：

1. **账号层与房间层分离。** `character` 是账号资产，`room_character` 是房间快照；房间不直接改角色库。
2. **身份可插拔。** 密码、Steam、手机、第三方 OAuth 都是 `user_identity`，不是不同用户表。
3. **MVP 不阻塞于 Steam。** 先做访客 + 邮箱/密码；Steam 后置。
4. **密码与 token 不落明文。** 密码用 Argon2id；会话和邮件 token 只存哈希。
5. **角色库版本化。** 每次修改生成新版本；房间快照不可变；赛后保留才写回库。
6. **默认私密。** 角色、历史、偏好默认只对本人可见。

## 1. 身份与登录

### 1.1 登录方式

| 方式 | 阶段 | 说明 |
| --- | --- | --- |
| 访客 | MVP | 临时 user，可加入房间；可升级为正式账号 |
| 邮箱 + 密码 | MVP | Argon2id、邮箱验证、重置、限流 |
| Steam | Phase 2 | Web 用 Steam OpenID 2.0；客户端用 Steamworks auth ticket；绑定 SteamID64 |
| 手机 | 待定 | 中国区可选；手机号只存哈希与脱敏显示 |
| 第三方 OAuth | 待定 | B 站 / 微信等，按合规与用户习惯决定 |

### 1.2 访客规则

- 访客可以加入房间、创建临时角色、参与游戏。
- 访客不能创建房间（建议；防止匿名开房和滥用）。
- 访客角色默认只存在临时账号；要长期保留必须升级为正式账号。
- 访客 30 天不活跃自动清理；升级后保留 user id、角色、历史与偏好。

### 1.3 访客升级

- 已登录访客调用升级接口，补充邮箱与密码。
- 在同一个 `user` 上新增 password identity，`user.status` 从 `guest` 改为 `active`。
- 不新建 user，不复制角色库；角色、历史、偏好原地保留。
- 如果邮箱已被占用，返回冲突，不自动合并。

### 1.4 账号合并

- MVP 不支持两个正式账号自动合并。
- Steam 身份已属于另一个 user 时，提示登录该账号；不自动合并。
- 后续可做“人工确认合并”，需要二次验证与冷却期。

### 1.5 密码与会话

- 密码：Argon2id；最少 10 位；禁止明文日志。
- 邮箱验证：24 小时 token；未验证可登录，但不能创建房间。
- 重置密码：30 分钟单次 token；重置后撤销全部会话。
- 会话：256-bit 随机 token；只存 SHA-256 哈希；HttpOnly + Secure + SameSite=Lax Cookie。
- CSRF：状态变更请求带 `X-CSRF-Token`。
- 登录限流：5 次/分钟/IP，10 次/小时/邮箱。
- 登录/注册必须同意服务条款、隐私政策和“去标识化对局数据用于模型优化”；不同意不能登录。
- 注册时生成不可变的 `public_id`，用于搜索和公开资料；内部 `id` 不对外暴露。
- 公开资料只含昵称、头像、public_id；角色背景、隐藏信息、节点信息不公开。
- 对局档案、好友、黑名单、邀请、私聊、审核员权限见 `14_account_archive_social_voice.md`。

## 2. 用户层 Schema

### 2.1 `user`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK，自增 |
| `display_name` | varchar(64) | not null |
| `avatar_url` | varchar(255) | null |
| `status` | varchar(16) | not null，`guest` / `active` / `disabled` / `deleted` |
| `locale` | varchar(16) | not null，默认 `zh-CN` |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |
| `last_login_at` | datetime | null |
| `deleted_at` | datetime | null |

索引：`(status, created_at)`。

### 2.2 `user_identity`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id`，index |
| `provider` | varchar(16) | not null，`password` / `steam` / `phone` / `oauth_bilibili` / `oauth_wechat` |
| `provider_user_id` | varchar(128) | not null |
| `email` | varchar(255) | null |
| `email_normalized` | varchar(255) | null，唯一（MySQL 允许多个 NULL） |
| `password_hash` | varchar(255) | null；仅 password provider |
| `email_verified` | boolean | not null，默认 false |
| `created_at` | datetime | not null |
| `last_used_at` | datetime | null |

约束：

- `unique (provider, provider_user_id)`。
- `password` provider 必须有 `password_hash` 和 `email_normalized`。
- `steam` / `phone` / `oauth_*` provider 的 `password_hash` 必须为 null。

### 2.3 `user_preference`

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `user_id` | bigint | PK，FK `user.id` |
| `language` | varchar(16) | not null，默认 `zh-CN` |
| `content_rating` | varchar(16) | not null，`all_ages` / `mature` |
| `preferred_ruleset` | varchar(32) | null |
| `preferred_genre` | varchar(32) | null |
| `preferred_difficulty` | varchar(16) | null，`story` / `standard` / `hardcore` |
| `voice_mode` | varchar(8) | not null，`text` / `voice` / `mixed` |
| `accessibility_json` | json | null |
| `privacy_json` | json | null |
| `notification_json` | json | null |
| `blocked_tags_json` | json | null |
| `updated_at` | datetime | not null |

### 2.4 `character`（账号级角色库）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `owner_id` | bigint | FK `user.id`，index |
| `ruleset_id` | varchar(32) | not null |
| `schema_version` | varchar(16) | not null |
| `name` | varchar(64) | not null |
| `portrait_url` | varchar(255) | null |
| `sheet_json` | json | not null |
| `backstory` | text | null |
| `hooks_json` | json | null |
| `level` | int | null |
| `status` | varchar(16) | not null，`draft` / `active` / `archived` / `deleted` |
| `source` | varchar(16) | not null，`created` / `imported` / `session` |
| `version` | int | not null，默认 1 |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |
| `deleted_at` | datetime | null |

索引：`(owner_id, status, updated_at)`、`(owner_id, ruleset_id)`。

### 2.5 `character_revision`（实现表）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `character_id` | bigint | FK `character.id`，index |
| `version` | int | not null |
| `sheet_json` | json | not null |
| `change_note` | varchar(255) | null |
| `created_at` | datetime | not null |

约束：`unique (character_id, version)`。

### 2.6 `room_character`（房间层，房间内快照）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `room_id` | bigint | FK `room.id`，index |
| `member_id` | bigint | FK `room_member.id`，index |
| `character_id` | bigint | FK `character.id`，null |
| `ruleset_id` | varchar(32) | not null |
| `schema_version` | varchar(16) | not null |
| `snapshot_json` | json | not null |
| `approval_status` | varchar(16) | `draft` / `submitted` / `approved` / `rejected` |
| `approval_report_json` | json | null |
| `retention` | varchar(16) | `pending` / `kept` / `exported` / `discarded` |
| `created_at` | datetime | not null |
| `updated_at` | datetime | not null |

约束：

- `unique (room_id, member_id)`。
- 审核通过后 `snapshot_json` 不可改；游戏中只追加状态事件，不重写快照。
- `character_id` 可为空：预制卡、访客临时卡没有库角色。

### 2.7 `user_session`（实现表）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id`，index |
| `token_hash` | char(64) | unique，not null |
| `ip` | varchar(45) | null |
| `user_agent` | varchar(255) | null |
| `created_at` | datetime | not null |
| `expires_at` | datetime | not null |
| `revoked_at` | datetime | null |

### 2.8 `email_token`（实现表）

| 列 | 类型 | 约束 |
| --- | --- | --- |
| `id` | bigint | PK |
| `user_id` | bigint | FK `user.id`，index |
| `type` | varchar(16) | `verify_email` / `reset_password` |
| `token_hash` | char(64) | unique，not null |
| `expires_at` | datetime | not null |
| `used_at` | datetime | null |
| `created_at` | datetime | not null |

## 3. 角色库生命周期

### 3.1 状态

```text
draft → active → archived
  ↑        │         │
  └────────┴─────────┘
        deleted（软删除）
```

- `draft`：新建但未完成。
- `active`：可用于房间。
- `archived`：不在默认列表，可恢复。
- `deleted`：软删除；保留 30 天后清理。

### 3.2 创建、导入、复制

- 新建：写 `character` + `character_revision` v1，`source=created`。
- 导入：校验规则集 schema、版本、点数、装备；通过后写库，`source=imported`。
- 复制：复制当前 `sheet_json`，新角色名加“副本”，`source=created`。
- 修改：更新 `character.sheet_json`，`version+1`，插入 `character_revision`。

### 3.3 进房与快照

1. 玩家在等待区选择库角色，或新建/导入。
2. 系统创建 `room_character`，复制当前 `sheet_json` 到 `snapshot_json`。
3. 房间审核只改 `room_character.approval_status` 和报告。
4. 游戏中状态变更写事件与房间状态，不写回 `character`。

### 3.4 赛后处理

| 选择 | 行为 |
| --- | --- |
| 保留 | 以 `snapshot_json` 更新库角色，生成新版本；无库角色则新建 `character`，`source=session` |
| 导出 | 生成 JSON/PDF；不改库 |
| 丢弃 | `room_character.retention=discarded`；房间快照留存用于审计，不进库 |

- 保留操作必须二次确认，避免把战斗中的临时状态误写回库。
- 同一房间的同一角色只能保留一次；重复请求幂等。

## 4. 删除、导出与保留

| 项 | 默认策略 |
| --- | --- |
| 访客不活跃 | 30 天清理 |
| 会话 | 30 天有效，可主动撤销 |
| 邮箱验证 token | 24 小时 |
| 重置密码 token | 30 分钟，单次 |
| 账号软删除 | 立即停用、撤销会话、匿名化显示名 |
| 账号硬删除 | 30 天后删除个人信息 |
| 房间事件日志 | 180 天；账号删除后保留匿名化 id |
| 角色快照 | 随房间保留；账号删除后匿名化 |
| 数据导出 | 本人可导出资料、偏好、角色与版本、房间历史摘要 |

导出不包含其他玩家的 DM 频道内容；语音若后续启用，单独同意、单独保留期限。

## 5. API 契约

Base：`/api/v1`。  
认证：Web 用 HttpOnly session cookie；后续移动端可用 Bearer token。  
所有状态变更请求要求 `Idempotency-Key`（创建、保留、导出）。

### 5.1 认证

| 方法 | 路径 | 认证 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| POST | `/auth/guest` | 无 | `{}` | 201 `{user, preferences}` + Cookie |
| POST | `/auth/register` | 无 | `{email, password, display_name, locale?}` | 201 `{user, verification_required:true}` |
| POST | `/auth/login` | 无 | `{email, password}` | 200 `{user}` + Cookie |
| POST | `/auth/logout` | 会话 | `{}` | 204 |
| GET | `/auth/me` | 会话 | — | 200 `{user, identities, preferences}` |
| POST | `/auth/verify-email` | 无 | `{token}` | 204 |
| POST | `/auth/resend-verification` | 会话 | `{}` | 202 |
| POST | `/auth/password/forgot` | 无 | `{email}` | 202（始终返回，避免枚举） |
| POST | `/auth/password/reset` | 无 | `{token, new_password}` | 204 |
| POST | `/auth/upgrade` | 访客会话 | `{email, password}` | 200 `{user}` |
| POST | `/auth/steam/start` | 会话 | `{}` | 200 `{redirect_url}`（Phase 2） |
| GET | `/auth/steam/callback` | 无 | query | 302 + Cookie（Phase 2） |
| POST | `/auth/identities/steam/link` | 会话 | `{ticket}` | 200（Phase 2） |
| DELETE | `/auth/identities/{id}` | 会话 | — | 204；最后一个身份不可解绑 |

### 5.2 资料与偏好

| 方法 | 路径 | 认证 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/me` | 会话 | — | 200 `{user, preferences}` |
| PATCH | `/me` | 会话 | `{display_name?, avatar_url?, locale?}` | 200 `{user}` |
| POST | `/me/avatar` | 会话 | multipart 图片 | 200 `{avatar_url}` |
| GET | `/users/{public_id}` | 登录 | — | 200 公开资料：昵称、头像、public_id |
| GET | `/me/preferences` | 会话 | — | 200 `{preferences}` |
| PATCH | `/me/preferences` | 会话 | 偏好字段 | 200 `{preferences}` |
| GET | `/me/sessions` | 会话 | — | 200 `{items}` |
| DELETE | `/me/sessions/{id}` | 会话 | — | 204 |
| DELETE | `/me/sessions` | 会话 | — | 204（保留当前会话） |
| POST | `/me/export` | 会话 | `{}` | 202 `{job_id}` |
| GET | `/me/export/{job_id}` | 会话 | — | 200 文件或 JSON |
| DELETE | `/me` | 会话 + 二次验证 | `{password? 或 steam_ticket?}` | 202 |

### 5.3 角色库

| 方法 | 路径 | 认证 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/me/characters?ruleset_id=&status=&q=&cursor=&limit=` | 会话 | — | 200 `{items, next_cursor}` |
| POST | `/me/characters` | 会话 | `{ruleset_id, schema_version, name, sheet_json, backstory?, hooks?, level?}` | 201 `{character}` |
| GET | `/me/characters/{id}` | 会话 | — | 200 `{character}` |
| PATCH | `/me/characters/{id}` | 会话 | `{name?, portrait_url?, sheet_json?, backstory?, hooks?, level?, change_note?}` | 200 `{character, version}` |
| POST | `/me/characters/{id}/duplicate` | 会话 | `{name?}` | 201 `{character}` |
| POST | `/me/characters/{id}/archive` | 会话 | `{}` | 204 |
| POST | `/me/characters/{id}/restore` | 会话 | `{}` | 204 |
| DELETE | `/me/characters/{id}` | 会话 | — | 204（软删除） |
| GET | `/me/characters/{id}/revisions` | 会话 | — | 200 `{items}` |
| GET | `/me/characters/{id}/revisions/{version}` | 会话 | — | 200 `{revision}` |
| POST | `/me/characters/import` | 会话 | multipart 或 JSON | 201 `{character}` |
| GET | `/me/characters/{id}/export?format=json 或 pdf` | 会话 | — | 200 文件 |

### 5.4 房间内角色（房间 API）

| 方法 | 路径 | 认证 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| PUT | `/rooms/{room_id}/me/character` | 会话 | `{character_id? 或 sheet_json?}` | 201 `{room_character}` |
| GET | `/rooms/{room_id}/me/character` | 会话 | — | 200 `{room_character}` |
| POST | `/rooms/{room_id}/me/character/retain` | 会话 | `{action: keep / export / discard, target_character_id?}` | 200 `{retention, character?}` |

## 6. 错误码与限流

### 6.1 错误格式

```json
{
  "error": {
    "code": "AUTH_INVALID_CREDENTIALS",
    "message": "邮箱或密码错误",
    "details": {},
    "request_id": "req_..."
  }
}
```

### 6.2 错误码

| Code | HTTP | 说明 |
| --- | --- | --- |
| `AUTH_INVALID_CREDENTIALS` | 401 | 邮箱或密码错误 |
| `AUTH_EMAIL_NOT_VERIFIED` | 403 | 邮箱未验证，不能建房 |
| `AUTH_SESSION_EXPIRED` | 401 | 会话过期或撤销 |
| `AUTH_RATE_LIMITED` | 429 | 触发限流 |
| `AUTH_CSRF_FAILED` | 403 | CSRF 校验失败 |
| `EMAIL_ALREADY_USED` | 409 | 邮箱已被占用 |
| `IDENTITY_ALREADY_LINKED` | 409 | 身份已绑定其他账号 |
| `IDENTITY_LAST_CANNOT_UNLINK` | 409 | 最后一个身份不可解绑 |
| `GUEST_UPGRADE_CONFLICT` | 409 | 升级邮箱冲突 |
| `CHARACTER_NOT_FOUND` | 404 | 角色不存在 |
| `CHARACTER_FORBIDDEN` | 403 | 非本人角色 |
| `CHARACTER_LIMIT_REACHED` | 409 | 角色数量超限 |
| `CHARACTER_SCHEMA_INVALID` | 422 | 角色卡 schema 不合法 |
| `CHARACTER_RULESET_MISMATCH` | 422 | 规则集或版本不匹配 |
| `CHARACTER_IMPORT_TOO_LARGE` | 413 | 导入文件过大 |
| `ROOM_CHARACTER_IMMUTABLE` | 409 | 快照已锁定，不能改 |
| `VALIDATION_ERROR` | 422 | 参数校验失败 |

### 6.3 限流

| 动作 | 限制 |
| --- | --- |
| 登录 | 5 次/分钟/IP；10 次/小时/邮箱 |
| 注册 | 3 次/小时/IP |
| 访客创建 | 10 次/小时/IP |
| 密码重置 | 3 次/小时/邮箱 |
| 角色创建 | 30 次/天/用户 |
| 角色导入 | 10 次/天/用户 |
| 数据导出 | 1 次/小时/用户 |

## 7. 验收用例

- [ ] 访客加入房间 → 升级为正式账号 → 角色与历史保留。
- [ ] 注册 → 验证邮箱 → 登录 → 新建角色 → 修改生成 v2 → 查看版本历史。
- [ ] 同一角色进两个房间 → 两个 `room_character` 快照互不影响。
- [ ] 房间内修改不影响库角色；赛后保留才生成新版本。
- [ ] 丢弃只留房间快照，不进库。
- [ ] Steam 身份已绑定其他账号 → 409，不自动合并。
- [ ] 解绑最后一个身份 → 409。
- [ ] 密码重置 token 单次有效，过期失败。
- [ ] 登录限流触发 429。
- [ ] 导入非法 schema → 422；超大文件 → 413。
- [ ] 删除账号 → 会话撤销、显示名匿名化、30 天后硬删除。
- [ ] 导出包含资料、偏好、角色与版本，不包含他人 DM 频道内容。

## 8. 开放问题

- 访客是否允许创建房间（当前建议：不允许）。
- 中国区是否首发手机号登录；短信成本与实名要求。
- Steam 接入用 OpenID、Steamworks，还是两者都做。
- 角色是否允许公开分享；分享链接的权限与撤回。
- 账号删除后房间事件日志保留多久、匿名化到什么粒度。
- 两个正式账号是否支持人工合并，合并后的角色冲突如何处理。
- 角色数量上限（当前建议 50）与单卡大小上限（当前建议 2 MB）。

## 9. 下一步

1. 确认本文的身份、访客升级、角色库版本与 API 契约。
2. 把本文的表结构落成 SQLAlchemy 模型与迁移。
3. 把错误码、限流、验收用例落成测试。
4. 再写房间 API 与事件 schema。
5. 以上完成后再开始编码。
