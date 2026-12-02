# 事件 Payload Schema

> 版本：v0.1  
> 更新：2026-12-02  
> 状态：规格阶段，尚未开始编码  
> 上位文档：`01_product_spec.md`、`05_run_sheet_schema.md`

## 0. 结论

事件日志是房间的唯一时间线：状态变更、判定、叙事、地图、投票、频道消息都落事件。事件只追加，支持回放、重连、审计和未来 Kafka。

事件必须带三个隔离字段：

- `channel`：`dm` / `table` / `system`
- `visibility`：`dm` / `table` / `player:<id>` / `public`
- `canon`：只有 DM 或系统确认的事实为 true，AI 建议默认 false

玩家频道只读 `channel=table` 且 `visibility` 允许的事件；DM 频道额外读 `channel=dm`；私聊只读 `channel=whisper` 且自己是参与者。

## 1. 事件信封

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `event_id` | bigint | 存储主键，不承担业务排序 |
| `room_id` | bigint | 房间 |
| `seq` | bigint | 房间内连续序号，排序用；`(room_id, seq)` 唯一 |
| `scene_id` | bigint | 可选，场景层 |
| `node_id` | varchar(64) | 可选，节点层 |
| `scope_type` | varchar(16) | `room` / `scene` / `node` / `player` / `channel` |
| `type` | varchar(64) | 事件类型 |
| `schema_version` | int | payload 版本 |
| `channel` | varchar(8) | `dm` / `table` / `whisper` / `system` |
| `visibility` | varchar(24) | `dm` / `table` / `player:<id>` / `public` |
| `author_type` | varchar(16) | `player` / `dm` / `ai` / `system` |
| `author_id` | bigint | 玩家、DM 或 AI 实例 |
| `canon` | boolean | 是否已确认事实 |
| `payload` | json | 类型相关 |
| `client_message_id` | varchar(64) | 可选，幂等 |
| `created_at` | datetime | UTC |

约束：

- `(room_id, seq)` 唯一且必填；房间内排序只看 `seq`。
- `event_id` 只做存储主键，不用于跨房间业务排序。
- 表只追加，不更新、不删除；修正用新事件表达。
- 玩家可见事件不得包含 `dm` 频道的秘密原文。
- 节点事件只走 `dm` / `system`，不进玩家频道。
- `whisper` 只给指定玩家；不进 AI 上下文、不进导出、不进评测。
- NPC 回答只能使用该 NPC 的 `knowledge_scope`，不能全知。

## 2. 事件类型

### 2.1 房间与成员

| 类型 | channel | payload |
| --- | --- | --- |
| `room.created` | system | `{host_id, settings_snapshot}` |
| `room.settings_updated` | system | `{changed_fields, before, after}` |
| `room.state_changed` | system | `{from, to, reason}` |
| `member.joined` | system | `{member_id, user_id, role, is_ai, seat_no}` |
| `member.left` | system | `{member_id, reason}` |
| `member.ready` | system | `{member_id, ready}` |
| `member.kicked` | system | `{member_id, by, reason}` |
| `member.disconnected` | system | `{member_id, reason}` |
| `member.reconnected` | system | `{member_id, restored_from_seq}` |
| `presence.updated` | system | `{member_id, online, at}` |
| `voice.state_changed` | system | `{member_id, mic_on, listening, speaking}` |

### 2.2 角色与投票

| 类型 | channel | payload |
| --- | --- | --- |
| `character.submitted` | system | `{member_id, room_character_id, schema_version}` |
| `character.approved` | system | `{member_id, room_character_id, report}` |
| `character.rejected` | system | `{member_id, room_character_id, report}` |
| `vote.started` | table | `{vote_id, options, ends_at, weights}` |
| `vote.cast` | system | `{vote_id, member_id, choice, weight}` |
| `vote.closed` | table | `{vote_id, result, tally, tie_break}` |

### 2.3 会话与回合

| 类型 | channel | payload |
| --- | --- | --- |
| `session.contract_confirmed` | system | `{run_sheet_id, version}` |
| `session.started` | table | `{started_at, target_min, ai_fill_count}` |
| `session.paused` | table | `{by, reason}` |
| `session.resumed` | table | `{by}` |
| `session.ended` | table | `{reason, actual_min, ending_id}` |
| `turn.started` | table | `{turn_no, actor_ids, focus_member_id}` |
| `action.declared` | table | `{member_id, text, client_message_id}` |
| `message.created` | table/dm/whisper | `{message_id, author_id, text, visibility}` |
| `npc.question` | table | `{player_id, npc_id, text}` |
| `npc.response` | table | `{npc_id, text, knowledge_scope}` |
| `intent.parsed` | system | `{member_id, intent, confidence, tool_plan}` |
| `node.armed` | dm | `{node_id, act_id, scene_id}` |
| `node.triggered` | dm | `{node_id, triggered_by}` |
| `node.generated` | dm | `{node_id, parent_node_id, scene_id, kind}` |
| `node.resolved` | dm | `{node_id, resolution, consequences}` |
| `node.gap_detected` | dm | `{node_id, gaps, difficulty}` |
| `node.guidance` | dm/table | `{node_id, level, text, visible_to}` |

### 2.4 判定与状态

| 类型 | channel | payload |
| --- | --- | --- |
| `tool.called` | system | `{tool, args, call_id}` |
| `tool.result` | system | `{call_id, ok, result, error}` |
| `check.resolved` | table | `{actor_id, skill, dice, target, dc, success, detail}` |
| `damage.applied` | table | `{target_id, amount, type, before_hp, after_hp}` |
| `state.changed` | table/system | `{target_type, target_id, field, before, after, reason}` |

### 2.5 叙事与 DM

| 类型 | channel | payload |
| --- | --- | --- |
| `narrative.requested` | system | `{scope, context_ref, model}` |
| `narrative.delta` | table/dm | `{message_id, delta, model}` |
| `narrative.completed` | table/dm | `{message_id, text, finish_reason, usage}` |
| `dm.suggestion` | dm | `{suggestion_id, kind, options, consequences, expires_at}` |
| `dm.approved` | system | `{suggestion_id, by}` |
| `dm.intervened` | dm/table | `{message_id, text, visibility}` |
| `dm.ai_paused` | system | `{by}` |
| `dm.ai_resumed` | system | `{by}` |
| `dm.ai_takeover` | system | `{reason, host_member_id}` |
| `dm.human_resume` | system | `{member_id}` |
| `dm.canon` | dm/table | `{text, source, visibility}` |

规则：

- `dm.suggestion` 永远 `canon=false`，只进 DM 频道。
- DM 批准后，发 `dm.approved` + `narrative.completed` 到 table。
- DM 直接说话：`dm.canon`，`canon=true`，按 DM 选择的频道记录。
- AI 在玩家频道的叙事不得引用 DM 频道原文。

### 2.6 地图与时钟

| 类型 | channel | payload |
| --- | --- | --- |
| `scene.activated` | table | `{scene_id, name, map_mode}` |
| `map.token_added` | table | `{scene_id, token_id, name, avatar_url, position, visibility}` |
| `map.token_moved` | table | `{scene_id, token_id, from, to, moved_by}` |
| `map.marker_added` | table | `{scene_id, marker_id, kind, position, label, visibility}` |
| `map.zone_revealed` | table | `{scene_id, zone_id, visibility}` |
| `map.fog_updated` | table | `{scene_id, changes}` |
| `clock.tick` | system | `{elapsed_min, remaining_min, act_id}` |
| `clock.wrap_warning` | table | `{remaining_min, reason}` |
| `clock.extended` | table | `{by, extra_min, new_target_min}` |

### 2.7 安全与结算

| 类型 | channel | payload |
| --- | --- | --- |
| `safety.flag` | system | `{member_id, kind, note}` |
| `moderation.action` | system | `{target_id, action, reason}` |
| `report.created` | system | `{reporter_id, target_id, category, text}` |
| `character.retained` | system | `{member_id, character_id, version}` |
| `character.exported` | system | `{member_id, format}` |
| `character.discarded` | system | `{member_id, room_character_id}` |
| `character.died` | table | `{member_id, character_id, cause, node_id}` |
| `graveyard.entry_created` | system | `{character_id, adventure_count, died_at}` |
| `friendship.requested` | system | `{requester_id, addressee_id}` |
| `friendship.accepted` | system | `{requester_id, addressee_id}` |
| `friendship.declined` | system | `{requester_id, addressee_id}` |
| `friendship.blocked` | system | `{user_id, target_id}` |
| `report.created` | system | `{report_id, reporter_id, target_id, category}` |
| `feedback.submitted` | system | `{feedback_id, target_type, rating, source}` |
| `room.closed` | system | `{closed_at, reason}` |
| `system.error` | system | `{code, message, detail}` |
| `llm.fallback` | system | `{from_model, to_model, reason}` |

## 3. Payload 示例

### 3.1 `check.resolved`

```json
{
  "actor_id": 12,
  "skill": "侦查",
  "dice": [42],
  "target": 55,
  "dc": 50,
  "success": true,
  "detail": "42 ≤ 55，成功",
  "tool_call_id": "call_01"
}
```

### 3.2 `state.changed`

```json
{
  "target_type": "character",
  "target_id": 88,
  "field": "hp",
  "before": 12,
  "after": 7,
  "reason": "damage",
  "source_event_id": 10021
}
```

### 3.3 `narrative.delta`

```json
{
  "message_id": "msg_01",
  "delta": "门缝里透出冷光，",
  "model": "deepseek-chat",
  "usage": { "prompt_tokens": 2100, "completion_tokens": 12 }
}
```

### 3.4 `dm.suggestion`

```json
{
  "suggestion_id": "sug_01",
  "kind": "next_beat",
  "options": [
    { "label": "地下室传来敲击声", "consequence": "推进真相，增加压力" },
    { "label": "守塔人的日志被风吹开", "consequence": "给线索，降低难度" },
    { "label": "灯塔再次熄灭", "consequence": "触发失败条件" }
  ],
  "expires_at": "2026-12-02T12:35:00Z"
}
```

### 3.5 `vote.cast`

```json
{ "vote_id": 7, "member_id": 3, "choice": "fill", "weight": 1.5 }
```

### 3.6 `map.token_moved`

```json
{ "scene_id": "basement", "token_id": "player_2", "from": "stairs", "to": "archive" }
```

## 4. 隔离与泄露检查

- 每条事件写入前校验 `channel` 与 `visibility`。
- 玩家频道查询条件：`room_id=? AND channel='table' AND visibility IN ('table','public','player:<id>')`。
- 私聊查询条件：`room_id=? AND channel='whisper' AND 当前用户是参与者`；AI/DM/导出/评测都不读。
- DM 频道查询条件：`room_id=? AND channel IN ('dm','table','system')`。
- 泄露检测：对玩家可见事件的 `payload` 做秘密原文扫描；命中即拒绝写入并告警。
- 不把 `dm.suggestion` 的 `payload` 复制到 table 事件；只发批准后的叙事。
- 事件日志不存密码、token、完整 Prompt；Prompt 另存调试库并设保留期限。

## 5. 回放与重连

- 对话流由 `message.created` 组成；导出档案以事件日志为唯一源，不单独维护聊天表。
- 回放顺序：房间内按 `(room_id, seq)`；跨房间分析用 `created_at`。
- 重连：客户端带 `last_seq`，服务端补发该房间后续事件；重连不受迟到加入限制。
- 状态快照：每 N 条事件或每幕结束存一次快照；重放从最近快照开始。
- 事件不可变；修正用新事件，保留原事件。
- 事件保留：默认 180 天；账号删除后作者 id 匿名化。

## 6. 版本与幂等

- `type` 与 `schema_version` 一起解释 payload。
- 新增字段用可选字段；删除/改语义升 major。
- `client_message_id` 与 `event_key` 用于幂等：同一键只落一条事件。
- 工具调用用 `call_id` 关联 `tool.called` 与 `tool.result`。
