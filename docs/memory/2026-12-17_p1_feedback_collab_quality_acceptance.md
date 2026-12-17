# 2026-12-17 P1 反馈增强、协同采样与 8 条生成质量缺口验收

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md`（P1）。  
> 验收模型：真实 `deepseek-flash`（`LLM_PROVIDER=openai_compatible`，非 mock，无静默回退）。  
> 回归：全量测试 **890 passed**；分层检查 **PASS**（11 层 / 134 app 模块 / 0 未归属）。

## 一、P1-1 反馈入口增强

- 新增领域模块 `app/domain/agent_feedback.py`：
  - 原因标签数据表：`跳戏 / 重复 / 解释腔 / 事实错误 / 节奏太快 / 节奏太慢 / NPC 不一致 / AI 越权 / 有帮助`（按赞/踩限定适用标签）；
  - 标签与备注以结构化前缀写入 `Feedback.comment`（`[agent-feedback:tags=...]`），不改表结构，旧纯文本评论兼容；
  - 提供编码/解码、校验与按原因聚合函数。
- 后端：
  - `POST /api/v1/feedback/agent-message` 新增 `reason_tags` 校验（未知标签/与赞踩不匹配/数量过多返回 422）；
  - 新增 `GET /api/v1/feedback/agent-message/reasons` 下发标签规则，前端不重复硬编码；
  - `list_feedback` 返回解析后的 `reason_tags` 与 `note`；`analytics_summary` 增加按原因聚合；
  - `summarize_agent_feedback` 在总数与 `by_agent` 下增加 `by_reason`，并接入跨房间飞轮聚合。
- 前端：
  - 保持气泡右下角紧凑 👍/👎；点击即记录评分并弹出可选原因面板，支持标签多选与一句话备注；
  - 面板交互阻止冒泡，不破坏气泡点击记笔记；资源版本更新至 `20261217-01`。
- 确定性验证：`tests/test_agent_message_feedback.py` 覆盖编码往返、校验错误、KP/AI 玩家/角色 Agent 按原因聚合与静态界面契约。

## 二、P1-2 协同事件采样补齐

- 事件账本补齐采样字段：
  - GM 故事筹备修改：`story.prep.updated`；`room.published` 记录 `story_brief_edited` / `story_brief_note_count`；`story.finalized` 记录 `story_brief_applied`；
  - AI 提议：创建消息记录 `narrative_seq`；采纳/跳过系统消息记录 `proposal_id` / `proposal_status` / `proposal_member_id`；
  - 玩家编辑/纠偏：`action.declared` 与 `question.answered` 记录 `edit_count` / `input_type` / `client_elapsed_ms`；
  - 轮转违规：越序行动时记录 `turn.violation`（审计写入失败不改变原 `NOT_YOUR_TURN` 错误）。
- `summarize_collaboration` 新增采样指标：
  - `story_collaboration`：故事改稿/草稿批准/驳回/采用率；
  - `ai_proposal_followups`：采纳/拒绝后的下一回合完成率与有效推进率；
  - `player_collaboration`：编辑次数/纠偏/失败/回退/恢复回合与恢复完成率；
  - `ask_player`、`terminal_wait`（信息/代价率与响应率）；
  - `turn_taking`：人类轮转与 AI 重复提议、抢话、越权代答、越序违规计数；旧数据缺少元数据时不误报代答违规。
- 接入 `flywheel_service` 跨房间聚合与 `report_markdown`；`kp_agent` / `ai_player_agent` 独立补充 `penalties` / `rewards` 规则并接入 `failure_attribution`。
- 确定性验证：`tests/test_collaboration_sampling.py`（纯函数 + 故事筹备/发布事件集成）与 `tests/test_evolution_v2.py` 的越序审计断言。

## 三、消化真实 LLM 评审 8 条问题

- 生成器/领域层规则（数据表 + 确定性补齐，不覆盖模型语义内容）：
  1. NPC 差异化：按序号轮换欲望/恐惧/弱点/口吻/回避模板；场景简报增加 `catchphrase`，检查同场景重复；
  2. 反派实体化：`antagonist` 字段（goal/means/voice/pressure），或标记 NPC；
  3. 主角 stakes：`protagonist_profile` 补齐 `stakes / personal_cost / relationship_binding / fear` 并写入每个 `scene_card.protagonist_stakes` 与上下文；
  4. 关键道具来源：`key_item_provenance`（setup_node/source_node/owner_type/owner/acquire_path/source_note）；
  5. 物品归属：`required_facts` 补充/校验持有与获取路径；区分角色物品与节点道具；
  6. reveal 前 setup：`foreshadowing_plan` 缺失前置 plant/advance 时确定性补齐，审查保留 `foreshadowing.payoff_without_setup` 硬 error；
  7. 时间锚：生成 `timeline_anchors`（相对时间优先于正文环境词），校验多时段缺锚、数字时间矛盾、潮汐/旧夜混用；
  8. 单幕密度：按档位/幕限制 `required_facts + foreshadow_ops`，超出报 `pacing.info_overload_per_scene`。
- 分层 LLM 提示与蓝图字段同步（`antagonist`、`timeline_anchors`）。
- 确定性验证：`tests/test_story_quality_gaps.py` 对每类构造错误样本验证拦截/补齐。

## 四、真实模型验收（`scripts/p1_quality_acceptance.py`）

- 环境：全新 SQLite `data/p1_quality_acceptance_20261217d.db`；`STORY_PIPELINE_LLM_ENABLED=true`；目标 30 分钟生成式故事（海洋/调查/黑暗）。
- 分层六阶段全部 `ok`（`outline` attempts=2，其余 1）；开局耗时 294.51s；故事《潮线之下的低语》。
- 生成质量：
  - `story_review` 确定性审查：`ok=true`，error 0，warning 0；独立 `story_quality_issues` 为空；
  - 深度报告：`antagonist_present=true`、`npc_distinct=true`、`protagonist_stakes_present=true`、`protagonist_stakes_in_scene_briefs=true`、`key_item_provenance_count=1/1`、`timeline_anchor_count=4`、节点覆盖率 100%、角色档案完整率 1.0；
  - 旧 8 类问题命中：确定性检查 0 类；真实 LLM 深度评审旧类别 0 类。
- 真实 LLM 深度评审：`deepseek-flash`，`max_tokens=16384`（此前 8192 在较长响应上曾出现空正文，提高后成功），`llm_review_used=true`；返回 8 条新的软 warning（主题代价错位、潮汐时间压缩、关键道具兑现、结局反转缺前置等，均非旧 8 类同名问题），不阻断确定性硬门槛。
- 运行与协同采样：真实模型行动 1 回合 `action_error=""`；提交 KP 反馈（原因 `factual_error` + `npc_inconsistent`，备注“时间线与现场线索不一致”）后：
  - `list_feedback` 回读 `reason_tags` 与 `note` 一致；
  - `summarize_collaboration.feedback.by_agent.kp_agent.by_reason` 正确聚合；
  - 新协同指标产出正常（人类行动回合 1、违规 0）。
- 产物：`data/golden/eval/p1_quality_acceptance_20261217.json`。

## 五、遗留与后续

- 真实 LLM 评审仍会提出新的剧情/物理一致性软问题（本次 8 条新 warning），属于 P2 可选评审闭环/提示回灌的输入，不影响 P1 旧 8 类缺口验收。
- `story_pipeline_llm_enabled` 仍默认关闭；真实 LLM 深度评审仍默认关闭。
- 下一阶段按 v5 计划进入 P2：可选 LLM 评审闭环、分层生成缓存/异步与默认策略、长档与实验管理。
