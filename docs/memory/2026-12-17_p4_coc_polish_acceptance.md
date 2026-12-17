# 2026-12-17 P4 CoC 打磨验收：AI 辅助 KP 真实模型升级

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md` 第十四节（P4，2026-12-17 启动）。  
> 验收模型：真实 `deepseek-flash`（`LLM_PROVIDER=openai_compatible`，非 mock）。  
> 回归：全量测试 **913 passed**；分层检查 **PASS**（11 层 / 137 app 模块 / 0 未归属）。

## 一、P4 计划已固化
- 在 v5 演进文档新增第十四节：P4-1 AI 辅助 KP 升级、P4-2 CoC 多人 + AI 辅助 KP 真实模型验收、P4-3 CoC 规则缺口清点、P4-4 CoC 模组库扩充、P4-5 共享 Redis 实连与预生成持久化。
- 主线明确聚焦 CoC 打磨，DnD/custom 暂不扩功能，保留平台共用能力。

## 二、P4-1 AI 辅助 KP 升级（已完成首版）

### 实现
- 配置新增（`.env.example` 同步）：
  - `GM_ASSIST_LLM_ENABLED=true`（默认启用；mock 测试环境走规则摘要）
  - `GM_ASSIST_MODEL`（默认主模型）
  - `GM_ASSIST_MAX_TOKENS=2048`
  - `GM_ASSIST_HISTORY_LIMIT=12`
- LLM 阶段：
  - `openai_compat` 新增 `phase="gm_assist"` 系统指令：要求 2–4 条具体可执行建议（NPC 反应、调查引导、节奏/风险、备选分支与后果），不替玩家行动、不直接输出公开叙事、不把 KP 机密建议公开给玩家、不复述内部节点 ID/工具名；输出 `{"narration": "..."}`；
  - 支持 `gm_assist_model` 与 `gm_assist_max_tokens` 独立预算。
- `GameService.gm_assist` 重构：
  - 先在短事务内组装 KP 上下文：当前节点/引导/场景卡/拍数、后续节点、已发现线索、NPC 目标与秘密、暗线线程、仅 `story_injection=kp` 的角色资料、最近叙事、`case_facts`/`gm_truth`、会话历史与 KP 当前提问；
  - 在事务外调用真实 LLM，避免网络调用占用数据库事务；
  - 成功：`from=llm_kp_assist`，事件记录 usage；失败/空返回：显式前缀“（AI 辅助模型暂不可用，以下为规则摘要）”并记 `from=story_assist_fallback`、`llm_error`，不伪装成模型建议；
  - 保留确定性规则摘要作为 mock/降级路径；原有 `assist_seq` 采纳率与 `gm.assist` dm 频道事件不变；
  - 前端 GM 辅助面板标签改为“KP 助手”，沿用 KP Agent 反馈控件。
- 新增 `tests/test_kp_assist.py` 覆盖：
  - 真实 LLM 路径上下文与事件/usage 记录；
  - LLM 失败显式降级标记与错误记录；
  - `phase=gm_assist` 提示词/预算/模型选择。

### 真实模型验收（`scripts/coc_kp_assist_acceptance.py`）
- 新库：`data/coc_kp_assist_acceptance_20261217.db`；`coc7e / core_coc7e / the_sleepless_castle`（黑鸦堡的雨夜）；人类 KP + 1 名玩家（艾达·莫罗），`dm_mode=true`。
- 开局 4.37s；真实模型行动 1 回合 9.01s，无错误，当前节点 `kn_01`。
- KP 提问：“玩家刚在大厅调查旧钟和画像。作为 KP，我下一步怎样推进更自然，同时保持压迫感？”
- AI 辅助结果：
  - `source=llm_kp_assist`，耗时 3.42s；
  - tokens：prompt 3827 / completion 224 / total 4051（reasoning 38）；
  - 建议内容具体引用当前场景与 NPC：用“雨还在下”做计时器、脚印水光变淡、让维尔太太被问画钉时回避“旧主人”、旧钟擦痕水渍、给出分支与节奏建议，符合不替玩家决定的约束；
  - 事件 `gm.assist` 为 `dm/dm` 频道，`from=llm_kp_assist`。
- 采纳与反馈链路：
  - GM 将建议改写后发送到桌面，`assist_seq=18`；
  - `gm_assist_queries=1 / gm_narrations=1 / assist_adoption_rate=1.0`；
  - KP 反馈写入 `agent:kp_agent:gm-assist-18`，score 5，原因 `helpful`，备注“KP 辅助建议可执行”。
- 产物：`data/golden/eval/coc_kp_assist_acceptance_20261217.json`。

## 三、后续 P4 待办
- P4-2：CoC 多人真实模型验收（人类 KP + AI 辅助 + 2 玩家；AI 主持 + 2 玩家 + AI 同伴；分头/暗线隔离/轮转统计）；
- P4-3：CoC 7e 规则缺口清点（战斗/法术/幸运/成长/推骰等）；
- P4-4：CoC 模组库扩充到每档 3–5 个；
- P4-5：共享 Redis 前缀登记/授权确认后实连与预生成持久化。
