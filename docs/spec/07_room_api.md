# 房间 API 契约

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：规格阶段，尚未开始编码  
> 上位文档：`01_product_spec.md`、`02_user_account_api.md`、`06_event_schema.md`

## 0. 结论

房间 API 围绕 9 个状态：`lobby`、`voting`、`starting`、`playing`、`wrapping`、`ended`、`closed`、`paused`、`cancelled`。

- 房主管房间设置、踢人、暂停、延长、取消。
- DM 只管叙事、AI 闸门和改判；DM 由房主开启 DM 模式后自动获得。
- 玩家管行动、准备、角色卡、投票。
- 旁观只读。
- 所有状态变更写事件；实时消息走 WebSocket，HTTP 负责命令与查询。

Base：`/api/v1`。  
认证：session cookie；WebSocket 握手校验会话。  
幂等：创建、加入、投票、保留、导出支持 `Idempotency-Key`。

## 1. 权限

| 操作 | 房主 | DM | 玩家 | 旁观 | AI |
| --- | --- | --- | --- | --- | --- |
| 改房间设置 | ✅ | ❌ | ❌ | ❌ | ❌ |
| 踢人 | ✅ | ❌ | ❌ | ❌ | ❌ |
| 开始/暂停/延长/结束 | ✅ | 建议 | ❌ | ❌ | ❌ |
| 准备 | ✅ | ✅ | ✅ | ❌ | 系统 |
| 提交角色卡 | ✅ | ✅ | ✅ | ❌ | 系统 |
| 投票 | ✅ | ✅ | ✅ | ❌ | ❌ |
| 玩家频道发言 | ✅ | ✅ | ✅ | ❌ | ✅ |
| DM 频道发言 | ❌ | ✅ | ❌ | ❌ | ✅ |
| 暂停 AI 玩家频道 | ❌ | ✅ | ❌ | ❌ | ❌ |
| 批准/改写 AI 建议 | ❌ | ✅ | ❌ | ❌ | ❌ |
| 查看 DM 频道 | ❌ | ✅ | ❌ | ❌ | ✅ |
| 地图操作 | ✅ | ✅ | 受限 | ❌ | 工具 |

说明：

- 房主和 DM 可以是同一个人；权限叠加。
- 非 DM 模式没有 DM 角色，AI 直接写玩家频道。
- 玩家不能直接改状态；地图与角色状态走工具/事件。

## 2. 大厅与房间

| 方法 | 路径 | 权限 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/rooms` | 登录 | `q, tag, status, ruleset, language, cursor, limit` | `{items, next_cursor}` |
| POST | `/rooms` | 登录 + 已验证 | `{title, tags, ruleset_id, dm_mode, difficulty, min_players, recommended_players, max_players, allow_ai, max_ai, allow_late_join, character_policy, map_mode, voice_mode, time_target_min, visibility}` | 201 `{room}` |
| GET | `/rooms/{room_id}` | 登录 | — | `{room, members, run_sheet_summary}` |
| PATCH | `/rooms/{room_id}` | 房主 | 可改设置字段 | `{room}` |
| POST | `/rooms/{room_id}/join` | 登录 + 已验证 | `{as_spectator?}` | 200 `{member}` |
| POST | `/rooms/{room_id}/reconnect` | 原成员 | `{last_seq?}` | 200 `{room, member, room_character, last_seq}` |
| DELETE | `/rooms/{room_id}/members/me` | 成员 | — | 204 |
| POST | `/rooms/{room_id}/members/{member_id}/kick` | 房主 | `{reason?}` | 204 |
| POST | `/rooms/{room_id}/members/me/ready` | 成员 | `{ready: boolean}` | 204 |
| POST | `/rooms/{room_id}/ai-members` | 房主 + lobby | `{profile_id, name?, character?}` | 200 `{room view}` |
| PUT | `/rooms/{room_id}/ai-members/{member_id}/character` | 房主 + lobby | `{profile_id, character:{source:"pregen", id}}` | 200 `{room view}` |
| DELETE | `/rooms/{room_id}/ai-members/{member_id}` | 房主 + lobby | `{profile_id}` | 200 `{room view}` |

标签存储：`tags` 写入 `room_tag`，统一小写、去空格；搜索按标签索引查。  
限制：

- `dm_mode` 和 `difficulty` 只在创建房间时设定，之后不可改。
- `PATCH` 只在 `lobby` 可改；`playing` 后只能改无玩法影响的展示字段。
- 访客、未验证邮箱只能浏览大厅，不能建房或加入；返回 403。测试阶段由鉴权层开关放行，房间服务不写绕过逻辑。
- `join` 在 `playing` 时只有 `allow_late_join=true` 且当前是场景间隙才允许；否则可 `as_spectator=true` 旁观。
- `reconnect` 不受迟到加入限制，也不设超时：房间未 `closed` 前，按原成员 ID 放行，恢复座位、角色、DM 权限和未读事件。
- 人数上限 `max_players`；AI 占座。

## 3. 角色卡

| 方法 | 路径 | 权限 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/rooms/{room_id}/me/character` | 成员 | — | `{room_character}` |
| PUT | `/rooms/{room_id}/me/character` | 成员 | `{character_id? 或 sheet_json?}` | 201 `{room_character}` |
| POST | `/rooms/{room_id}/me/character/retain` | 成员 | `{action: keep / export / discard, target_character_id?}` | 200 `{retention, character?}` |

- `PUT` 复制库角色或内联卡到 `room_character`；审核通过后快照锁定。
- 房主 DM 模式跳过规则集硬校验，由 DM 直接批准；AI 参考报告不阻断。
- `retain` 只在 `wrapping` / `ended` 可用；`keep` 生成库角色新版本。

## 4. 补 AI 投票

| 方法 | 路径 | 权限 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/rooms/{room_id}/vote` | 成员 | — | `{vote}` |
| POST | `/rooms/{room_id}/vote/ballots` | 成员 | `{choice: fill / no_fill / wait}` | 204 |
| POST | `/rooms/{room_id}/vote/restart` | 房主 | `{}` | 201 `{vote}` |

规则：

- 系统在人数达标 + 全员准备时自动创建投票。
- 房主 1.5 票，其他真人 1 票；AI/旁观 0。
- 最高票当选；平票进入第二轮；二轮平票由房主决定；30 秒弃权默认等待。
- 等待后新玩家加入或 5 分钟后可重投；房主也可手动重启。
- 投票结果写 `vote.closed` 事件。

## 5. 开局与节奏

| 方法 | 路径 | 权限 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| POST | `/rooms/{room_id}/start` | 房主 | `{}` | 202 `{state}` |
| POST | `/rooms/{room_id}/pause` | 房主 | `{reason?}` | 204 |
| POST | `/rooms/{room_id}/resume` | 房主 | `{}` | 204 |
| POST | `/rooms/{room_id}/extend` | 房主 | `{extra_min}` | 200 `{target_min}` |
| POST | `/rooms/{room_id}/end` | 房主 | `{reason?}` | 202 |
| POST | `/rooms/{room_id}/cancel` | 房主 | `{reason?}` | 204 |

- `start` 只在 `voting` 已闭合或无需投票时可用；不能绕过投票结果。
- `extend` 每次最多 +15 分钟，记录 `clock.extended`。
- `end` 进入 `wrapping`，不是直接 `ended`；收尾和角色保留完成后再 `ended`。

## 6. 事件与实时

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/rooms/{room_id}/events?after_seq=&channel=` | 成员 | 补历史事件；玩家只能拿 table/system 可见事件 |
| GET | `/rooms/{room_id}/presence` | 成员 | 成员在线、麦克风、听筒、发言状态 |
| WS | `/ws/rooms/{room_id}` | 成员 | 实时消息、状态、地图、投票、时钟、presence |
| POST | `/rooms/{room_id}/actions` | 成员 | `{text, client_message_id}`；玩家声明行动或回答同意 |
| POST | `/rooms/{room_id}/messages` | 成员 | `{channel: table / dm / whisper, target_member_ids?, text, client_message_id}` |
| POST | `/rooms/{room_id}/report` | 成员 | `{target_id, category, text}` |

WebSocket 消息格式与事件信封一致；服务端按 `visibility` 过滤后再推送。

- `actions` 是玩家向 AI DM 声明行动或回答“同意/继续”的入口；AI 解析后调用工具。
- `messages` 的 `whisper` 只给指定玩家，不进 AI 上下文、不进导出、不进评测。
- 玩家之间可以开麦公开交流或私聊；私聊 AI 不知道。

## 7. DM 控制

| 方法 | 路径 | 权限 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/rooms/{room_id}/dm/state` | DM | — | `{suggestions, key_nodes, party_gaps, secrets_summary, clock, ai_paused}` |
| POST | `/rooms/{room_id}/dm/ai/pause` | DM | `{}` | 204 |
| POST | `/rooms/{room_id}/dm/ai/resume` | DM | `{}` | 204 |
| POST | `/rooms/{room_id}/dm/suggestions/{id}/approve` | DM | `{edited_text?}` | 200 `{message_id}` |
| POST | `/rooms/{room_id}/dm/intervene` | DM | `{text, channel: dm / table}` | 200 `{message_id}` |

- DM 频道内容只对 DM 返回。
- `approve` 把草稿发到玩家频道，写 `dm.approved` + `narrative.completed`。
- `pause` 只暂停玩家频道；DM 频道继续产生建议。
- DM 直接发言写 `dm.canon`，`canon=true`。

## 8. 地图

| 方法 | 路径 | 权限 | 请求 |
| --- | --- | --- | --- |
| GET | `/rooms/{room_id}/scenes` | 成员 | — |
| GET | `/rooms/{room_id}/scenes/{scene_id}` | 成员 | — |
| POST | `/rooms/{room_id}/scenes/{scene_id}/activate` | DM / 系统 | `{}` |
| POST | `/rooms/{room_id}/scenes/{scene_id}/tokens` | DM / 工具 | `{name, avatar_url, position, visibility}` |
| PATCH | `/rooms/{room_id}/scenes/{scene_id}/tokens/{token_id}` | DM / 工具 | `{position?, visibility?}` |
| POST | `/rooms/{room_id}/scenes/{scene_id}/tokens/{token_id}/move` | DM / 工具 | `{to}`；玩家没有直接移动入口，由 AI 根据行动调用工具 |
| POST | `/rooms/{room_id}/scenes/{scene_id}/reveal` | DM / 工具 | `{zone_id, visibility}` |

- 玩家只能看到自己可见的 token 与区域。
- 玩家没有地图移动按钮，也不直接调用移动接口；玩家只描述行动，AI 通过 `move_token` 工具更新位置。
- 服务端校验迷雾、距离、场景和权限；AI 不直接写像素。
- 所有地图变更先过鉴权层与工具网关，见 `15_agent_tool_auth.md`。
- 地图变更全部落事件，支持重连回放。

## 8.5 赛后 10 分钟

`ended` 后保留 10 分钟窗口，`room.auto_close_at = ended_at + 10 分钟`；到点由后台任务改为 `closed`。

| 方法 | 路径 | 权限 | 说明 |
| --- | --- | --- | --- |
| GET | `/rooms/{room_id}/post-game` | 成员 | 赛后摘要、剩余时间、可做动作 |
| GET | `/rooms/{room_id}/archive/export?format=json 或 pdf` | 成员 | 直接返回文件；窗口内可用 |
| POST | `/rooms/{room_id}/friend-requests` | 成员 | `{target_user_id}` |
| POST | `/friends/requests/{id}/accept` | 接收人 | 接受好友 |
| POST | `/friends/requests/{id}/decline` | 接收人 | 拒绝好友 |
| POST | `/friends/block` | 登录 | `{target_user_id}` |
| POST | `/rooms/{room_id}/reports` | 成员 | `{target_id, category, text, evidence_event_ids}` |
| POST | `/rooms/{room_id}/feedback` | 成员 | `{target_type, target_id, rating, text, tags}` |

- 举报分类：`slacking` / `malicious` / `cheating` / `abuse` / `other`。
- 反馈目标：`ai_gm` / `dm`；记录 `source=real_session`、模型和 Prompt 版本，进入真实评测集。
- `closed` 后写接口返回 `ROOM_CLOSED`；读接口按归档策略返回或 404。

## 9. 错误码

| Code | HTTP | 说明 |
| --- | --- | --- |
| `ROOM_NOT_FOUND` | 404 | 房间不存在 |
| `ROOM_STATE_INVALID` | 409 | 当前状态不允许该操作 |
| `ROOM_FULL` | 409 | 人数已满 |
| `ROOM_JOIN_CLOSED` | 409 | 不允许加入 |
| `NOT_HOST` | 403 | 非房主 |
| `NOT_DM` | 403 | 非 DM |
| `NOT_MEMBER` | 403 | 非房间成员 |
| `VOTE_OPEN` | 409 | 已有进行中的投票 |
| `VOTE_CLOSED` | 409 | 投票已结束 |
| `CHARACTER_NOT_APPROVED` | 409 | 角色卡未通过审核 |
| `CHARACTER_SNAPSHOT_LOCKED` | 409 | 快照已锁定 |
| `LATE_JOIN_CLOSED` | 409 | 不在场景间隙或房间不允许 |
| `CHANNEL_FORBIDDEN` | 403 | 无权访问该频道 |
| `AUTH_VERIFICATION_REQUIRED` | 403 | 未验证邮箱，只能浏览大厅 |
| `GUEST_NOT_ALLOWED` | 403 | 访客不能建房或加入 |
| `RECONNECT_DENIED` | 403 | 非原成员、已被踢或房间已结束 |
| `ROOM_CLOSED` | 410 | 10 分钟赛后窗口已过，房间已销毁 |
| `RATE_LIMITED` | 429 | 触发限流 |

## 10. 状态转移约束

| 当前 | 允许动作 |
| --- | --- |
| `lobby` | 加入、准备、提交角色、投票（自动）、开始、取消 |
| `voting` | 投票、重投、开始、取消 |
| `starting` | 系统补 AI、生成契约、进入 `playing`；失败回 `lobby` |
| `playing` | 消息、工具、地图、暂停、延长、结束、迟到加入（场景间隙）、重连 |
| `paused` | 恢复、结束、取消、重连 |
| `wrapping` | 角色保留/导出/丢弃、评价、结束 |
| `ended` | 赛后 10 分钟：导出、好友、举报、反馈、只读回放 |
| `closed` | 只读归档；写接口返回 `ROOM_CLOSED` |
| `cancelled` | 只读 |

任何非法转移返回 `ROOM_STATE_INVALID`，不写状态事件。
