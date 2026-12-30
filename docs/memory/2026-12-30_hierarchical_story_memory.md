# 14.8B 分层语义记忆 / 阶段语义截断（2026-12-30）

> 对应演进计划 14.8.2 工作项 B。目标：把运行期上下文压缩从固定窗口+前缀摘要
> 升级为按故事结构组织的回合层/小阶段/大阶段/全局层记忆；权威状态仍是真相源，
> 分支/新链摘要隔离，确定性摘要兜底，LLM 语义摘要异步版本化替换。

## 1. 领域模型与阶段划分

新增 `app/domain/story_memory.py`（`story_memory.v1`）：

- **作用域** `active_scope(state)`：活动故事链 `chain_id` + 活动动态分支 `branch_id`
  （无分支为空串）；`scope_key` 用于隔离与查询。
- **阶段推导** `derive_stage_plan(run_sheet, state)`：
  - 小阶段 = `key_nodes` 中已推进/当前节点（`state.resolved_nodes/current_node_id`），
    记录 `stage_id/node_id/title/node_kind/act_id/order/status`；未到达节点只进入
    `future_node_ids/titles` 用于泄漏校验，不作为记忆注入；
  - 大阶段 = 按 `run_sheet.acts`（或 `duration.acts`，缺失时按节点跨度配置）把节点序列
    切分为幕；不含硬编码中文节点名/规则集逻辑；
  - 阶段状态仅来自权威 `state_json`（`resolved_nodes/current_node_id`），不额外维护副本。
- **确定性摘要**：
  - `render_small_stage_summary`：节点目标（guidance story/standard）、区间内公开事件
    节选（仅 table/public、非 dm，按 `node.resolved` 事件切分）、关联已发现线索、
    evidence（event_ids/event_seqs/turn_ids/clue_ids/node_id）；
  - `render_big_stage_summary`：聚合所属小阶段摘要与证据 ID；
  - `render_global_summary`：当前目标、故事主线、已推进/待推进、已发现线索、核心事实、
    未解决伏笔、关键关系、已形成结论、结局约束；
  - 全部文本先经 `redact_text(private_terms + hidden_terms)` 脱敏再裁剪；
    `hidden_terms` 在调查模式/不可见注入策略下包含角色私有字段与角色名。
- **预算选择** `select_memory_layers`：按层级预算（默认 small 140 / big 80 / global 200）
  从最新往前保留，单条超预算裁剪文本，输出保留/裁剪计数、字符统计与来源（deterministic/llm）。
- **LLM 一致性门禁** `validate_llm_summary`：拒绝空/过短/过长、暗线秘密原文、
  不可见角色名/私有词、未来节点标题/ID、未知节点/线索 ID（含 `clue_ids` 引用）；
  不通过则丢弃并回退确定性摘要，被拒文本不落库。

## 2. 持久化、版本与回滚

- 迁移 `0042_story_memory_summaries` / 模型 `StoryMemorySummary`：
  `room_id/level/stage_id/node_id/act_id/chain_id/branch_id/version/source/status/
  text/summary_json/evidence_json/source_event_ids_json/clue_ids_json/turn_id/
  turn_from/turn_to/redacted_count/model/llm_error`，唯一键
  `(room_id, level, stage_id, chain_id, branch_id, version)` 与作用域/阶段索引。
- `StoryMemoryService.update_room_memory(session, room, turn_id=...)`：
  在短事务写确定性摘要（内容不变跳过；变化则写新版本并将旧 active 标记 superseded）；
  在开局 `start` 与主场景回合结束 `act` 触发。
- `StoryMemoryService.build_hierarchical_memory(...)`：
  按当前作用域取 active 摘要；小/大阶段优先使用 active LLM 版本，否则确定性新鲜计算；
  全局层实时由权威状态/账本重算；经预算选择输出 `global/big_stages/small_stages/
  summary_items/meta`（含来源与 persisted 统计）。
- `rollback_stage_summary(session, row_id)`：把指定版本重新设为 active 并 supersede 其他
  active 版本（支持语义摘要回退确定性版本）。
- **LLM 异步语义摘要**：
  - `StoryMemoryEnhancer` 进程内线程池，`schedule/wait/status/clear`；
  - `update_room_memory` 通过 `register_post_commit(session, cb)` 在事务成功提交后
    调度，不阻塞回合、不在事务内调用 LLM；
  - worker 短事务读快照→事务外调用模型（`_default_call` 真实模型/可注入测试 call）→
    校验→短事务行锁重查作用域并写 `source=llm` 新 active 版本；
  - 失败/超时/校验拒绝写 `status=discarded` 行记录 `llm_error`，保留确定性 active；
  - 模型调用写入 `llm_usage` 账本，`purpose=story_memory_summary`。
- 配置（`app/config.py`）：`story_memory_hierarchical_enabled=True`、
  `story_memory_llm_enabled=False`（默认关闭，验收显式启用）、
  `story_memory_llm_model/max_tokens/timeout/prompt_snippets/event_chars`、
  `story_memory_big_stage_node_span`、摘要长度上限、
  `memory_turn_layer_messages=4`、小/大/全局预算。

## 3. ContextService 分层装配

- 开启分层记忆时：
  - `messages` 只保留回合层最近 `memory_turn_layer_messages` 条全文（不再做前缀 digest；
    `_fit_messages(include_digest=False)`），仍保留原有脱敏与字符预算；
  - `memory.summaries` 使用预算选择后的紧凑分层摘要（global 在末尾，包含「当前目标」）；
    `memory.hierarchical` 保存完整层级、证据索引、预算/字符/来源/persisted 观测；
  - `memory.layers` 增加 `turn/small_stage/big_stage/global` 观测；
  - `context_meta.memory_hierarchical / memory_hierarchy` 输出 scope/budgets/chars/
    trimmed/sources/persisted/turn；
  - `_user_context`（真实模型用户消息）剥离 `hierarchical` 明细与 layers，仅发送紧凑
    摘要文本，避免观测数据重复占用 token。
- 关闭开关时保留旧版固定窗口+digest+legacy summary 行为（测试用于对照，默认开启）。

## 4. 自动测试

新增 `tests/test_story_memory.py` 8 项：

1. 阶段划分：小阶段包含 resolved/current、排除 pending，大阶段按 acts 映射，未来节点入校验集；
2. 确定性摘要字段完整/持久化/上下文装配（小/大/全局、turn 层、预算/来源观测、
   证据线索属于已发现线索）；
3. LLM 失败/超时回退确定性；含秘密/未来节点输出被丢弃且不落明文；有效 LLM 摘要版本化
   替换 active 并被上下文优先使用；`rollback_stage_summary` 回滚到确定性版本；
4. 校验门禁：秘密/不可见角色/未来节点标题与 ID/未知线索/过短/过长全部拒绝，合法 JSON 通过；
5. 秘密/不可见角色脱敏：摘要表与上下文记忆中均无暗线原文/隐藏角色名/隐藏背景，线索账本一致；
6. 分支与故事链作用域隔离：分支写入 branch_id 摘要、分支 LLM 摘要仅在活动分支可见；
   回滚/离开分支后主线只恢复主线摘要；不同 chain_id 摘要隔离；
7. 预算选择裁剪与长局 token/字符对比：8 回合房间分层历史字符下降、无 digest、权威
   `story_bible/world/required_facts` 与旧版一致；
8. 异步调度通过 `register_post_commit` 在事务提交后触发，事务内不调度。

门禁：

- 全量 MySQL 随机顺序 + 覆盖率门禁：**1173 passed / 行覆盖率 86.70%**；
- `scripts/layers.py check`：PASS（11 层 / 193 模块；新模块登记 L5）；
- `dev_up.py` 重启后四进程 `/health` 均 200。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/story_memory_acceptance.py`：60 分钟模组「退潮电台」真实房间 5 轮行动
  （含调查/询问/线索整理）；产物
  `data/golden/eval/story_memory_acceptance_20261230.json`：**passed=true**；
  - 真实模型完成 6 条叙事、无 `llm.fallback`；
  - 确定性小/大/全局分层摘要持久化（active 含 evidence/clue/turn 追溯）；
  - 同状态提示历史对比：旧版 **1304 字符 / 814 估算 token** →
    分层 **1078 字符 / 800 估算 token**（字符下降 17.3%，messages 12→4）；
  - 权威 `story_bible/world/state/discovered_clues/required_facts` 与旧版完全一致；
  - 真实房间 `required_fact_recall_avg=1.0`、确定性矛盾 0、keyframe error 0
    （6 条为 warning）；全局层保留「结局约束」；
  - 暗线秘密/不可见词未进入任何摘要；
  - 异步 LLM 语义摘要真实模型通过：`ok=true`、`version=4`、`source=llm`、
    `model=deepseek-flash`、耗时约 2.5s，前序确定性版本自动 superseded。
- 说明：本轮真实样本为 5 轮长局房间，未跑到终局（`ending_reached=false`），
  “45/60 分钟完整房间不退化对比”按计划后续补样本继续验证；当前已确认历史 token/
  字符下降且权威状态/必需事实/矛盾检查不退化。
