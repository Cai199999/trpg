# P1-3 Prompt / Context 统一版本与契约测试（2026-12-30）

> 对应演进计划 13.1 P1-3 / 13.2 第 3 项。目标：核心 Prompt 模板集中注册
> （template_id / version / hash）；上下文裁剪抽为纯函数并按 viewer/play_mode
> 做隐藏字段泄露契约测试；每次真实 LLM 调用记录 prompt hash / agent / phase /
> model / budget；质量中台可查询模板与用量归因。

## 1. Prompt 模板注册表（`app/domain/prompt_registry.py`）

`PROMPT_TEMPLATES` 数据化登记：
- `host_agent.system`（v1）：主主持系统提示（原 `SYSTEM_PROMPT` 单一真源，含 `__GM__` 占位符）；
- `host_agent.kp_ooc`（v1）：只读桌聊 OOC 提示（`__GM__` / `__PREP_NOTE__`）；
- `host_agent.story_prep`（v1）：故事筹备助手提示（`__GUIDANCE__`）；
- `story_generation.draft`（v1）：故事草稿策划提示（`__MODE_GUIDANCE__` / `__QUALITY_PROMPT__`）；
- `story_generation.stage.system`（v1）：分层故事阶段生成器系统提示（`__ROLE__` / `__TASK__` / `__OUTPUT__`）。

每个模板提供：
- `template_id`、`version`、`chars` 与 `sha256(template.text)`；
- `render_prompt_template` 只做显式占位符替换（模板 hash 稳定，不因房间变化）；
- `prompt_call_metadata(...)` 生成调用审计元数据：`template_id/template_version/template_hash`、
  `prompt_hash=sha256(规范化 messages JSON)`、`prompt_chars`、`agent`、`phase`、`model`、
  `budget {max_tokens, estimated_prompt_tokens}`、可选 `room_id`；
- `host_prompt_template_id/host_prompt_agent` 统一映射阶段 → 模板/Agent 身份（host_agent /
  kp_ooc_agent / story_prep_agent；故事生成统一 story_generation_agent）。

## 2. 上下文裁剪纯函数与可见性防线（`app/domain/prompt_context.py`）

- `compact_user_context(context)`：从 `OpenAICompatibleClient._user_context` 抽出的纯函数——
  移除已进 system prompt 的重复字段（ruleset.system_prompt/tool_catalog、keeper、scene_pressure 等）
  与内部诊断字段（context_meta/run_sheet/player_intent/play_mode/character_visibility/room_id 等）；
  分层记忆只保留摘要文本；required_facts 仅保留未覆盖项；无 DB/网络依赖。
- `prepare_llm_user_context(context, play_mode, story_injection, hidden_terms)`：
  序列化前统一应用 viewer/play_mode 可见性——调查模式或 `story_injection=kp/none` 时删除
  `character`/`party` 中 `STORY_PRIVATE_CHARACTER_FIELDS`（背景/暗线/钩子等）并清理
  `hidden_terms` 原文；饰演 `story_agent` 保持可见字段。
- `ContextService` 输出新增 `play_mode`、`character_visibility`（并写入 `context_meta`）与内部
  `room_id`；`_triggered_hooks_for_context` 在隐藏模式下返回空，`state` 中的
  `hook_meta/hook_pending/hook_status/hook_resolutions/hook_events_fired/hook_followups_fired`
  不再进入模型上下文。
- 隐藏角色信息链路修复：
  - `GameService._generated_story_request` 对正式故事生成的角色/队伍应用 `character_for_llm`，
    调查模式及饰演 kp 隐藏策略不再把私有角色字段送入故事生成 LLM；
  - `ToolRegistry._trigger_hook_events` 在调查/隐藏策略下不再按隐藏字段触发 `character.hook`
    事件或写入 `hook_meta/hook_pending`，避免通过事件/状态反灌提示；
  - 真实模型客户端 `_user_context` 委托 `prepare_llm_user_context`，确保 payload 层双保险。
- 黄金上下文快照：`data/golden/prompt/prompt_context_golden.json`
  固定调查隐藏模式输入 → 裁剪/投影后序列化前期望输出，测试逐字段比对并校验隐藏词不出现。

## 3. 调用审计与质量中台

- `OpenAICompatibleClient`（普通/流式/JSON 重试）与 `StoryStageLLM`、`StoryGeneratorService`
  故事草稿的 `record_llm_usage` metadata 统一写入 Prompt 审计元数据（含 room_id 归属列），
  `LLMResult.meta` 附带 `prompt_audit`。
- `llm_usage_service.prompt_usage_summary(...)` 基于用量账本 metadata 聚合：
  `by_agent_phase`、`by_template`（template_id@version#hash 前缀）、`by_model`、
  total tokens/cost/latency、unique_prompt_hashes 与最近记录明细（agent/phase/template/
  prompt_hash/budget/token）。
- 质量中台 API：
  - `GET /api/v1/quality-platform/prompts`：模板注册表（template_id/version/hash/chars）与
    配置版本；
  - `GET /api/v1/quality-platform/prompt-usage`：按 room/purpose/agent/template 过滤的 Prompt
    用量归因汇总与明细。

## 4. 自动测试

新增 `tests/test_prompt_registry_contracts.py` 7 项：
1. 模板集中注册、版本与 hash 稳定、SYSTEM_PROMPT 单一来源、阶段→模板/Agent 映射；
2. 模板渲染占位符替换（可为空 prep_note）与调用审计元数据字段/prompt_hash 敏感变化；
3. 黄金上下文快照逐字段一致；调查隐藏模式移除角色私有字段且清理 hidden_terms，
   保留可见姓名/职业；饰演 story_agent 保留私有字段；饰演 kp 隐藏；
4. ContextService 实测调查生成式房间：`play_mode/character_visibility` 正确、角色隐藏字段
   不进入 serialized payload、可见信息正常；
5. OpenAI 兼容客户端真实请求路径（httpx.MockTransport）：记录模板/版本/hash、prompt_hash
   与实际发送 messages 一致、agent/phase/model/budget 完整，LLMResult.meta 带 prompt_audit；
6. 质量中台 `/prompts` 与 `/prompt-usage` 查询模板版本/hash 与用量归因；
7. 故事分层阶段 LLM 调用记录 `story_generation.stage.system` 模板与预算元数据。

回归：Prompt/Context/故事阶段/AI 玩家/角色钩子等既有测试与全量对局回归通过；修复角色钩子
隐藏策略回归（调查/隐藏模式不触发隐藏 hook 事件）。

门禁结果：
- 全量 MySQL 随机顺序 + 覆盖率门禁：**1221 passed / 行覆盖率 86.95%**
  （`--cov=app --cov-fail-under=85`，690.31s）；
- `scripts/layers.py check`：PASS（11 层 / 202 模块；新增 `app/domain/prompt_registry.py`、
  `app/domain/prompt_context.py` 归属 L5）。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/prompt_contract_acceptance.py`；产物
  `data/golden/eval/prompt_contract_acceptance_20261230.json`：**passed=true（13 项检查）**。
- 调查模式新房间（custom_d100 / custom_lighthouse / generated / investigation，内联角色含
  背景/暗线/钩子哨兵字段）：
  - 真实模型故事草稿 `story_generation.draft` 模型 deepseek-flash，故事/事件/状态无隐藏
    哨兵泄漏；`gm:start/plan/narrate` 3 次真实调用均记录 host_agent.system 模板
    v1/hash/prompt_hash/agent/phase/model/budget，`character_visibility=hidden`，
    payload 无隐藏哨兵且可见姓名/职业正常；
  - 角色私有字段（背景/暗线/钩子）不再触发 `character.hook` 泄漏。
- 饰演模式新房间（人类 KP + AI 辅助，roleplay / generated / lighthouse 生成式）：
  - 真实故事生成（story_draft）与 `story_prep/start/plan/narrate` 4 次真实调用均记录完整
    Prompt 元数据；`story_injection=kp` 下隐藏字段不进入主持 prompt 或故事文本，可见信息正常；
  - `prompt_usage` 归因：调查房间 4 条 / 53,020 tokens / 4 unique prompt hash；饰演房间
    3 条 / 40,611 tokens / 3 unique prompt hash；story_draft 2 条 2,073 tokens；
    `by_template` 包含 `host_agent.system@v1#...` 与 `story_generation.draft@v1#...`；
    质量中台 `/prompts` 与 `/prompt-usage` 可查询模板版本/hash 与归因。
- 文档：本文件。

## 6. 迁移边界与后续

- 无数据库迁移；Prompt 审计复用 `llm_usage_record.metadata_json`（含 room_id 归属列），
  兼容既有用量账本查询；未覆盖的独立评测/角色类 Prompt 已有各自 `prompt_version` 字段，
  后续可继续迁移到统一注册表。
- P1-4 统一 Trace 与成本预算可直接复用 `prompt_hash/template_hash/budget` 元数据做预算
  熔断、告警与跨节点 trace 关联；`quality_platform.html` 当前通过质量中台 API 查询，
  页面面板可按需补充。
