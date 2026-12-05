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
| `entry_kind` | `session_start` / `action` / `repeated_action` / `question_answer` |
| `intent_label` | 规则意图：`combat/investigate/social/move/skill/item/rest/other`；开局固定 `session_start` |
| `intent_confidence` | 规则置信度 0–0.95；无信号时为 0 |
| `intent_signals` | 命中的关键词与成功工具信号（如 `tool:check`） |
| `intent_alternatives` | 次优意图及分数，便于人工复核 |
| `current_key_node` | 行动前节点 |
| `candidate_next_nodes` | 当前节点 `links` 的 `to/kind/condition/keywords` |
| `precondition_status` | 每条 link 的条件/关键词/排除词/是否满足 |
| `routing_decision` | 实际 next/outcome/auto/ending_id/source |
| `routing_reason` | `llm` / `auto` / `no_resolution` / `question_answer` |
| `guide_strategy` | 五级策略：`nudge/standard/story/spotlight/escalate` |
| `guide_attempt_count` | 同一节点已提示次数（节点推进后清零） |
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

- 意图是规则分类，不做语义模型推断；反讽、长句和复合行动可能落到 `other`。
- 引导策略已枚举并计次；达到阈值只发 `guide.exhausted` 诊断信号，
  **不会自动重规划**。
- 结局可达性已同时做结构图检查与语义条件检查；语义检查假设检定四态
  都可能出现、关键词总能输入。
- 重规划只在“提示耗尽/重复失败”且正常 link 全部不可用时，放宽一条既有边；
  不会创建新节点，也不会无条件跳关。
- 原始 LLM 输出可能包含秘密文本；快照只对房主开放，不进入玩家可见事件。
- 自定义模式的规则确定性最弱；CoC/DnD 的规则结果已经通过工具网关隔离。

## 下一步

1. ✅ 轻量意图分类（规则/工具信号优先，不增加每回合 LLM 调用）。
2. ✅ 引导策略枚举与尝试次数；连续失败写 `guide.exhausted`。
3. ✅ 只读诊断接口：路由/引导/RAG/一致性/图结构结论。
4. ✅ 条件阻塞后的恢复边重规划 + 语义结局可达性（固定点遍历）。
