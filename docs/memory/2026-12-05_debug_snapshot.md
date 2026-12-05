# TurnSnapshot：单回合调试快照（2026-12-05）

## 目标

在不改变路由、检定和叙事行为的前提下，把每一回合的输入、路由、RAG、
原始 LLM 输出、工具结果、最终叙事、节点推进、重规划与结局可达性
归档成一条结构化快照，供后续诊断 Agent 只读分析。

## 数据表（迁移 0015）

`turn_snapshot`：

- `room_id`、`turn_id`、`mode`（ai_gm/host_gm）
- `ruleset_mode`（coc/dnd/custom）、`node_id`、`intent_label`
- `payload_json`：完整快照
- `created_at`

索引：`(room_id, turn_id)`、`(room_id, created_at)`。

## payload 字段

| 字段 | 当前来源 |
| --- | --- |
| `player_input` | 行动原文 / 提问作答 / 空（开局） |
| `intent_label` | 暂为 `action` / `question_answer` / `session_start` / `repeated_action`；**还没有语义分类器** |
| `intent_confidence` | 暂为 `null` |
| `current_key_node` | 行动前节点 |
| `candidate_next_nodes` | 当前节点 `links` 的 `to/kind/condition/keywords` |
| `precondition_status` | 每条 link 的条件/关键词/排除词/是否满足 |
| `routing_decision` | 实际 next/outcome/auto/ending_id/source |
| `routing_reason` | `llm` / `auto` / `no_resolution` / `question_answer` |
| `guide_strategy` | 暂为空；当前系统只有通用 hint |
| `guide_attempt_count` | 暂为 0 |
| `rag_recalled_items` | `ContextService` 的 retrieval：seq/type/role/score/text |
| `raw_llm_output` | plan narration、plan tool_calls、narrate narration（截断） |
| `tool_calls` | 本回合工具调用与结果 |
| `final_narrative` | 清洗后的最终叙事 |
| `key_node_advanced` | 是否推进关键节点 |
| `secondary_node_logged` | 本回合是否触发 ask_player / open_secret_thread |
| `replan_triggered` | 暂为 false |
| `replan_reason` | 暂为空 |
| `ending_reachability_check` | 只读图检查：可达/不可达节点、环、结局列表 |
| `extra` | check_state / check_detail / fallback / usage / 问题 ID 等 |

## 写入点

- `GameService.start`：开局快照（session_start）。
- `GameService.act`：行动快照；重复行动也单独记录。
- `GameService.answer_question`：提问作答快照。
- 快照与叙事/埋点同事务写入，不额外调用 LLM。

## 读取接口

```text
GET /api/v1/rooms/{room_id}/snapshots?profile_id=<host>&turn_id=&limit=
GET /api/v1/rooms/{room_id}/feedback?profile_id=<host>
```

两个接口都只对房主开放。反馈明细与 `analytics` 的聚合互补。

## 当前边界

- 意图只是按入口粗分，**没有语义分类与置信度**。
- 引导策略仍是通用 hint，没有 SENNA 五级策略与尝试次数。
- 重规划尚未实现，快照只预留字段。
- 结局可达性目前是结构图检查（可达/不可达/环），不是语义条件可达性。
- 原始 LLM 输出可能包含秘密文本；快照只对房主开放，不进入玩家可见事件。
- 自定义模式的规则确定性最弱；CoC/DnD 的规则结果已经通过工具网关隔离。

## 下一步

1. 轻量意图分类（规则/工具信号优先，不增加每回合 LLM 调用）。
2. 引导策略枚举与尝试次数；连续失败触发诊断/重规划。
3. 诊断 Agent：只读 snapshots，输出路由/引导/RAG/一致性/图结构结论。
4. 重规划与语义结局可达性。
