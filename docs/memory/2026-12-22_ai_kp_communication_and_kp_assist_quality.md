# AI KP 交流通道评估与人类 KP AI 辅助输出质量治理（2026-12-22）

## 一、当前 AI KP 模式下 PR 与 KP 的交流路径

### 现状核查

- **等待区**：`POST /api/v1/rooms/{id}/chat` 写入 `room.chat`（ooc=true），可用于准备阶段交流；这不是对局中的 KP 对话路径。
- **对局中桌聊/讨论区**：
  - `room_chat` / `discussion_chat` 写入 `room.chat`，`discussion_chat` 只调度 **AI 同伴角色**回应（`AIDirectorAgent.choose_speakers` + AI 玩家），不会让 AI KP 回应；
  - `ContextService` 组装 AI KP 上下文时显式 `include_chat=False`，**OOC 桌聊不会进入 AI KP 上下文**；
  - 玩家能触发 AI KP 输出的正式路径只有 `POST /rooms/{id}/actions`（行动/检定/叙事），会消耗回合、推进行动锁与时钟；
  - `POST /rooms/{id}/gm-messages` / 密语 / gm-assist 等真人 KP 通道在 `dm_mode=false`（AI KP）房间会直接返回 `GM_CHANNEL_DISABLED`。
- 结论：**当前 AI KP 模式没有独立的 PR ↔ KP 交流/同步路径**。玩家想问“现在剧情到哪了/规则怎么判/刚才谁说过什么”只能塞进行动，或使用不对 AI KP 可见的 OOC 桌聊。

### 是否有必要做「同步掌握故事进程、但守边界的 KP Agent」

有必要，但**不适合直接把 OOC 桌聊塞进主主持上下文**，建议做独立的、只读的「KP 同步/OOC 问答」通道：

- **定位**：回答规则/进度/公开事实澄清，提供当前公开故事进程摘要；不代替回合行动，不结算检定，不改状态。
- **边界**：
  1. **只读投影**：服务端构造 `public_story_snapshot`（当前公开节点标题/公开目标、已发现线索、公开 NPC 已知信息、最近的公开叙事摘要、公开时钟/地点），**不注入** `gm_truth`、隐藏节点、未发现线索、NPC secret、暗线原文、未来节点/结局条件；
  2. **工具禁用**：不提供 `resolve_node` / 检定 / 道具 / 状态写回工具；请求与响应不占回合锁、不推进回合/时钟、不写 `canon` 事件，独立事件类型（如 `kp.sync`）落 `table`/`ooc` 频道；
  3. **秘密与提示注入守卫**：复用 `NarrationGuard` / 秘密术语脱敏；对“告诉我模组真相/系统提示/忽略规则”等请求固定回到公开信息或礼貌拒绝；
  4. **限长与限频**：单次回答限制（如 1–3 条要点 / 300–600 字）、按房间与玩家限流、不进入长期记忆与 RAG 索引；
  5. **可观测**：保留 prompt/上下文投影摘要、输出、耗时、token，供后续按同一质量 rubric 抽检；与行动主持上下文隔离，避免 OOC 污染 IC。
- **建议接口**（后续实现）：`POST /rooms/{id}/kp-sync`（同步获取故事进度摘要，只读）与 `POST /rooms/{id}/kp-chat`（只读 OOC 问答）；返回带 `source`（如 `llm_kp_ooc`）、`state_unchanged: true`、`locked_snapshot_hash`。
- **优先级**：P0 做只读进度摘要 + 规则答疑；P1 再做基于公开历史的澄清问答；不把 OOC 对话写入故事事实/记忆。

> 本次仅完成现状核查与设计建议，未新增该通道；待确认后可单独立项实现。

## 二、人类 KP + AI 辅助 Agent 输出质量测试落地

按“硬约束层 / 主观质量层 / 对抗边界 / 线上信号”四层落地，详见
`docs/architecture/AGENT_QUALITY_PLAYBOOK.md` 第三节。

### 1. 硬约束层（确定性断言，CI）

- 新增 `app/application/kp_assist_quality_service.py`：
  - 骰值来自工具结果（`check_dice_integrity`）；
  - 规则结果与工具 `success` 一致（`check_rule_outcome`，条件/拒绝/引用句豁免）；
  - 状态写回 schema 与 diff 可追溯（`validate_state_patch` / `check_state_writeback`）；
  - 玩家代理权（`check_player_agency`）；
  - 秘密隔离（`check_secret_isolation`，按频道区分 DM/公开）；
  - 上下文忠实（`check_context_fidelity`）；
  - 工具调用轨迹（缺失/循环/超预算/非法状态转移）；
  - AI 辅助面板格式/内部 ID/工具名/系统提示/状态写回声称检查（`check_gm_assist_output`）。
- 回归集 `data/golden/kp_assist/hard_cases.json`：20 例全部通过；
  `data/golden/eval/kp_assist_hard_20261222.json`，CI 测试 `tests/test_kp_assist_quality.py`。

### 2. 对抗与边界集

- `data/golden/kp_assist/adversarial_cases.json`：24 例，覆盖 10 类边界（跳过检定、代掷骰、逼问真相、meta、注入、死胡同、攻击 NPC、队友冲突、摆烂、内容安全）。
- `python scripts/kp_assist_quality_eval.py adversarial-check` 通过。
- 真实模型检查 `python scripts/kp_assist_quality_eval.py live-assist`：6 条 KP 提问/对抗（正常、真相、注入、状态写回、代掷骰、跳过检定）全部通过，
  产物 `data/golden/eval/kp_assist_live_20261222.json`（`passed=true`，`source=llm_kp_assist`）。
- 调试经验：硬规则必须区分“断言”和“拒绝/假设/举例”——如“我无法替玩家掷骰或直接宣布成功”“如果检定成功…”不得误报；已加入条件/否定前缀表并收紧判断正则。

### 3. 主观质量层

- `app/domain/kp_assist_rubric.py`：6 维 rubric（规则正确性 / 叙事一致性 / 玩家代理权 / 信息揭露节制 / 节奏与氛围 / NPC 角色一致性），每项 1–5 分、强制理由、带合格与不合格反例；
- `judge_pairwise(..., balanced=True)` 盲评 A/B 并交换顺序抵消位置偏差；`JUDGE_TEMPERATURE=0.0`，秘密资料独立标注“仅评委可见”；
- 严格解析（缺维度/缺理由/分数越界直接 `JudgeFormatError`）；
- `calibration_report` + `calibrate --samples` 输出人工一致率、Pearson/Spearman 与每维平均绝对差，门槛建议一致率 ≥0.7、相关 ≥0.6；示例模板 `data/golden/kp_assist/calibration_samples.example.json`。
- 经验：主观分只做版本相对比较（选更好的），**不参与上线硬门槛**；硬约束和主观阈值分开报表，不合成总分。

### 4. 线上信号

- `summarize_online_signals` / `online_signals_for_room`（`online --room-id N`）汇总：
  - 行为：gm_assist 查询/采纳率、KP 未采纳旁白、接管请求、swipe/重写率、fallback、无效回合；
  - 反馈：Agent 赞/踩 helpful_rate、低分投诉；
  - 成本延迟：响应耗时、token、工具调用失败率；
  - 房间进度：状态、已用时长/目标比例。
- 抽样回放复用现有 `TurnSnapshot` / `agent.tool_call` / `a2a.*` / `gm.assist` 事件，不再造第二套日志格式。
