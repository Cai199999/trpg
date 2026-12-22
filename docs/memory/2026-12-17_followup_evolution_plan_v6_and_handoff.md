# trpg-agent 后续演进计划与交接文档（v6，2026-12-17）

> 定位：本文件是 2026-12-17 工作结束时的**新总入口**，合并“后续演进计划”和“交接说明”。
> 上一级总图谱见 `docs/memory/2026-12-17_platform_map_and_evolution_handoff.md`；故事 Agent 拆分细节见 `docs/memory/2026-12-17_story_agent_split_evolution_plan.md`。

## 一、交接速览

- 分支：`feat/coc-3a-item-container`
- 当前提交：`2ea74f1`（已推送 `origin/feat/coc-3a-item-container`）
- Git 基线/回退点：
  - `story-agent-v1-baseline`（`dec8620`）：故事 Agent 拆分前基线；
  - `story-agent-split-v1`（`38be767`）：故事 Agent 与飞轮拆分首版。
- 回归状态：
  - 全量测试：**948 passed**（`.venv/bin/pytest -q`）；
  - 分层检查：**PASS**（11 层 / 147 app 模块 / 0 未归属）；
  - 飞轮 CI：`scripts/flywheel_ci.py` 通过（四档旧基线 warn，拆分基线与 Agent 基线 pass）。
- 真实模型验收产物：
  - `data/golden/eval/coc_rules_acceptance_20261217.json`（花幸运/推骰）
  - `data/golden/eval/coc_combat_acceptance_20261217.json`（简化回合制战斗/重伤濒死）
  - `data/golden/eval/coc_madness_acceptance_20261217.json`（疯狂到期/精神分析）
  - `data/golden/eval/story_agent_stage2_acceptance_20261217.json`（筹备 LLM + StoryPackage 主持输入）
  - 既有 P4-1/P4-2 验收产物：`coc_kp_assist_acceptance_20261217.json`、`coc_multiplayer_acceptance_20261217.json`、`coc_isolation_acceptance_20261217.json`
- 用户未跟踪文件（不要提交、不要删除）：
  - `data/_accept_boundary_run.py`
  - `data/test_trpg.db2`
  - `粘贴的图像.png`

## 二、今天已完成的工作

### 1. CoC 规则补齐（P4-3）
- **花幸运/推骰**（提交 `3675f54`）：
  - `coc_spend_luck`：普通失败技能/属性检定按差值扣幸运改成功，走效果账本；
  - `coc_push_check`：需新方法 `approach`，重掷同技能同难度，仅一次，失败标记更严重后果；
  - `ContextService.recent_check` 与规划提示，真实模型验收通过。
- **简化回合制战斗**（提交 `f437514`、`49fb645`）：
  - 通用规则无关状态机 `app/domain/combat.py`（保留 DnD 复用接口）；
  - CoC 适配 `app/rulesets/coc7e/combat.py`：先攻/回合/轮次、攻击对闪避对抗、伤害、敌方自动回合、防御姿态、战斗开始/结束；
  - 重伤 CON 保持意识、HP 0 濒死/昏迷、死亡豁免、濒死回合损失、急救每次受伤一次、队友稳定；
  - **护甲减伤明确不做**；高级战斗特性（贯穿、火器射程/装填/故障、近战 maneuver、多目标等）未实现；
  - 前端战斗/重伤 HUD（轮次、当前行动者、双方 HP/状态、死亡豁免、防御、急救快捷操作）。
- **疯狂持续与恢复**（提交 `dec8620`）：
  - 短暂疯狂按世界时钟 `duration_min` 自动到期，清理 conditions/madness/flags 并写 `sanity.bout_ended` 与历史；
  - `coc_psychoanalysis`：每 1440 世界分钟一次，成功清除长期疯狂并恢复 `1d3` SAN，永久疯狂拒绝；
  - 修复理智检定 SAN 损失被旧 sheet 覆盖的持久化缺陷。

### 2. 故事 Agent 拆分与飞轮拆分
- **阶段 1（提交 `38be767`，tag `story-agent-split-v1`）**：
  - Agent 边界：故事生成 Agent（L4，`story.generator` / `story.prep`）只负责开局前生成；对局主持 Agent（L5，`gm.coc/dnd/custom`）负责开局后主持；`gm.assist` 为独立 KP 辅助；
  - `AgentSpec.flywheel_scope` 明确作用域；
  - 飞轮拆分为：
    - `story_agent`（生成质量）：结构深度、事件图、规划一致性、生成审查、伏笔、叙事结构；基线 `data/golden/flywheel/agent_story.json`（score 0.853）；
    - `host_agent`（交互体验）：完成/结局、事实召回、线索可见性、安全契约、引导、协同、RAG/延迟；基线 `agent_host.json`（score 0.965）；
  - `flywheel_service` 输出 `flywheel_split` 与 `agent_flywheels.story_agent/host_agent`，报告新增拆分飞轮小节；`scripts/story_agent_split_baseline.py` 派生基线；`flywheel_ci.py` 默认校验新基线。
- **阶段 2（提交 `b05550a`）**：
  - `app/domain/story_package.py`：`StoryPackage v1` 只读契约（Blueprint/场景卡/正史节点/线索/NPC/结局/伏笔/世界事实），含 `canonical_hash` 与主持侧紧凑视图；Context 注入并以系统提示只读渲染；
  - `app/domain/session_overlay.py`：对局期 dynamic/recovery 节点与 generated 结局写入 `state["session_overlay"]`，不再回写生成期 `run_sheet`；通过 `effective_run_sheet` 合并运行期视图；
  - 配置隔离：`story_generation_model/prompt_version`、`host_agent_model/prompt_version`、`story_prep_llm_enabled/model/max_tokens`；
  - `story.prep` 升级为故事生成侧 LLM 筹备助手（真实模型；mock/失败显式 `deterministic` / `story_prep_fallback`）；
  - 真实模型验收通过。
- **阶段 3 首轮（提交 `2ea74f1`）**：
  - 从 `GameService` 拆出并委托：
    - `HostPlanService`：规划重试判断/提示、公开与暗骰去重、检定角色卡查找；
    - `TurnOrchestrator`：意图预分类/缓存/LLM hint 合并、行动者与角色卡选择；
    - `NarrationService`：失败线索脱敏、已知线索保护、已知短语归一、末尾提示拆分、正文裁剪、动作相似度；
    - `NodeResolutionService`：节点相关性、`resolve_node` 校验、LLM 漏调时自动推进、偏离检测。
  - `GameService` 保留薄委托方法，事件/快照/API/旧测试调用兼容。

## 三、当前架构与职责边界

### 故事生成 Agent（L4）
- 入口：`story_generator_service`（draft/layered generate）、`story_pipeline_service`（六阶段/缓存/预取）、`story_stage_llm_service`、`story_review_service`、`story_prep_service`（hybrid LLM 筹备助手）；
- 产出：`story_brief`、Blueprint、场景卡、正史节点/线索/NPC/结局/伏笔；`StoryPackage v1` 只读投影；
- 飞轮：`story_agent`；基线 `agent_story.json`；
- 不负责开局后主持，不调用对局工具。

### 对局主持 Agent（L5）
- 入口：`GameService.start / act`（plan + narrate 两阶段）；
- 已拆服务：`ContextService`、`HostPlanService`、`TurnOrchestrator`、`NarrationService`、`NodeResolutionService`、`ToolRegistry`、`SecretThreadService`、`AIDirectorAgent`、`AIPlayerService` 等；
- 输入：`StoryPackage` 只读视图 + 当前 state（含 session overlay 合并后的运行期视图）+ 最近消息/记忆/RAG/角色/NPC/线索/暗线边界；
- 飞轮：`host_agent`；基线 `agent_host.json`；
- 兼容：数据库 `story_injection="story_agent"` 保留旧值，语义为提交给 AI 主持 Agent；旧 `kp_agent` 反馈/基线保留。

### 其他独立 Agent
- `gm.assist`：真人 KP 的 AI 辅助顾问（真实 LLM，失败显式降级），`kp_agent` 飞轮；
- `ai.director` / `ai.player`：AI 同伴调度与只提议行动，`ai_player_agent` 飞轮；
- `character`：建卡 Agent；
- `item.agent`：道具 Agent；
- `secret.thread`：暗线私聊 Agent（独立上下文）。

## 四、后续演进计划 v6

### 优先级 1：阶段 3 剩余（对局主持代码职责拆分）
目标：让 `GameService` 从“大编排类”收敛为薄门面，同时不改变事件、快照、API 与真实模型体验。

建议切片：
1. **Start/Act 编排切片**
   - 抽 `ActionTurnService` / 扩展 `TurnOrchestrator`：行动锁、行动者/场景路由、规划上下文组装、工具执行前后编排；
   - `GameService.start` 抽 `SessionStartOrchestrator`（准备阶段校验、故事 finalize、开场叙事编排）；
2. **结果结算编排切片**
   - 抽 `TurnSettlementService`：回合快照、事件落库、进度/引导/重规划协调、状态保存；
   - 结局收束可抽 `EndingService`（与 `NodeResolutionService` 协同）；
3. **引导/拒绝/恢复切片**
   - 抽 `GuidanceCoordinator`：提示发放、五级引导、`_maybe_offer_hint`、`_is_deviation` 编排、`_refusal_replan`、恢复节点事件；
4. **验收**：
   - 每切一步保持全量测试通过并新增服务委托测试；
   - 用真实 `deepseek-flash` 新房间回归一次 AI 主持 action + 一次人类 KP/多人场景；
   - 目标：`GameService` 不再直接持有规划去重、叙事脱敏、节点相关性等细节逻辑。

### 优先级 2：阶段 4（反馈与飞轮基线升级）
1. 对局主持消息反馈目标从旧 `agent:kp_agent` 平滑迁移到 `agent:host_agent`（保留 `kp_agent` 兼容别名读取）；
2. 用拆分后的新真实房间分别刷新 `agent_story.json`（生成质量）与 `agent_host.json`（交互体验），旧 `v4_story_*` 保留为历史归档；
3. 报表默认展示拆分飞轮，CI 对两类基线分别输出 promote/reject/rollback；
4. 生成侧与主持侧分别记录模型/提示词版本（已具备配置与 `experiment_metadata` 字段）。

### 优先级 3：P4-4 CoC 模组库扩充
- 当前预设模组仅 2 个：`the_thirteenth_bell`（30 分钟）、`the_sleepless_castle`（45 分钟）；
- 目标每档（30/45/60）3–5 个可用 CoC 模组；
- 重点：线索具体性、NPC 差异化、反派实体化、时间锚、单幕密度、伏笔 setup/payoff、保底结局；
- 验收：内容包加载/关键节点/黄金测试 + 每档至少一次真实模型新房间跑通。

### 优先级 4：P4-5 共享 Redis 实连与预生成持久化
- 前置条件：在 `~/Workspace/RESOURCES.md` 确认 `trpg-agent:` 前缀/DB 已登记并获用户授权；
- 授权后验证 `RedisStageCache` 实连（禁止 `FLUSHALL/FLUSHDB/CONFIG SET/KEYS *`）；当前只做本地 file/memory 后端与单元测试；
- 预生成任务状态持久化（Redis/数据库任务表）与多实例互斥。

### 优先级 5：CoC 规则与体验后续（按需）
- **已完成**：花幸运/推骰、简化回合制战斗、重伤/濒死/死亡豁免/急救次数、疯狂持续到期与精神分析恢复；
- **明确不做**：护甲减伤、贯穿/大成功额外伤害、火器射程/装填/故障、近战 maneuver、多目标、医学/手术细分；
- **可选待补**：
  - 恐惧症/躁狂单独触发检定、神话典籍/怪物 SAN 损失表、长期护理/住院；
  - 法术/仪式/典籍/神话代价系统；
  - 单局技能成长与单局结束结算（跨局战役成长不做）；
  - 环境/旅行/追逐/载具/毒病溺水坠落规则（先明确产品边界）；
  - CoC 战斗/疯狂之外的角色面板精细化与自动化 UI 回归。

### 优先级 6：工程与质量债
- `GameService` 仍有 7000+ 行，阶段 3 后续继续拆分；
- StoryPackage 当前按正史 run_sheet 即时投影，后续可决定是否持久化冻结包/迁移校验；
- 前端缺自动化浏览器回归；SQLite 单写者在多人真实模型长跑前需切 MySQL 或限制单房间；
- 旧四档实验基线缺 experiment 元数据（CI 为 warn，不阻断），可在阶段 4 刷新。

## 五、常用命令与验收纪律

```bash
# 全量回归（当前基线 948 passed）
.venv/bin/pytest -q

# 分层检查（当前 11 层 / 147 模块）
.venv/bin/python scripts/layers.py check

# 飞轮基线校验
.venv/bin/python scripts/flywheel_ci.py

# 拆分飞轮基线派生（只读现有四档基线，不调用模型）
.venv/bin/python scripts/story_agent_split_baseline.py --dry-run

# 真实模型验收脚本（需 .env 中真实 provider/key）
.venv/bin/python scripts/coc_rules_acceptance.py
.venv/bin/python scripts/coc_combat_acceptance.py
.venv/bin/python scripts/coc_madness_acceptance.py
.venv/bin/python scripts/story_agent_stage2_acceptance.py
```

必须遵守：
- 只读写当前项目根目录；不修改、不 `cd` 执行、不安装/构建 `~/Workspace` 下其他同级项目；
- 共享 MySQL/Redis/MinIO 只连接使用，不重启、不清理、不删除；共享 Redis 前缀/授权未确认前不实连；
- 启动端口前查 `~/Workspace/RESOURCES.md` 与 `ss -ltn`，只用未登记端口；
- 真实模型验收用 `deepseek-flash`（非 mock）；mock 只验证链路；真实模型不可用/额度错误必须如实失败，不静默回退 mock；
- 未获用户确认不执行 `git push`；本次已获推送授权，后续提交/推送继续遵循该边界；
- 不提交用户未跟踪文件（见第一节）。

## 六、回退与故障处理

```bash
# 回到故事 Agent 拆分前基线
git checkout story-agent-v1-baseline

# 回到拆分首版
git checkout story-agent-split-v1

# 仅撤销某次拆分提交
git revert <commit>
```

- 数据/状态兼容：
  - `story_injection="story_agent"`、`agent:kp_agent` 反馈 ID、旧 `v4_story_*` 基线保留兼容；
  - 动态/恢复节点与兜底结局在 `state["session_overlay"]`，旧房间无 overlay 时 `effective_run_sheet` 自动回退 canonical run_sheet；
  - 旧房间无 `story_package` 字段时由 `ContextService` 即时投影构建。
- 飞轮报告异常时先跑 `flywheel_ci.py`，确认 baseline/experiment/decision；不要直接删除旧基线。

## 七、开始下一次对话的建议

1. 先读本文件；需要具体模块时再用 `scripts/layers.py find <关键词>`。
2. 若继续架构演进，直接说：“继续阶段 3，拆 ActionTurnService / TurnSettlementService”，并先确认当前测试与分层基线。
3. 若继续规则，先读 `docs/memory/2026-12-17_coc_rules_gap_inventory.md`，不要重做已完成的 P0-1/2/3/4/5，不要加入明确不做的护甲/高级战斗项。
4. 若做真实模型验收，按 `docs/memory/2026-12-17_p4_coc_polish_acceptance.md` 与各验收产物记录模型、场景、关键输出；保留逐回合阅读 GM 回复再推进的纪律。

## 八、2026-12-21 追加：阶段 3 第二批拆分

- 新增 `TurnSettlementService`（`app/application/turn_settlement_service.py`）：回合快照/回滚、无效回合记录、LLM 错误归类、进度标签/检定四态/路径快照/重复行动记忆/卡关计时。
- 新增 `GuidanceCoordinator`（`app/application/guidance_coordinator.py`）：提示发放与五级引导、引导字段快照、`refusal_replan` 恢复节点物化。
- 新增 `ActionTurnService`（`app/application/action_turn_service.py`）：行动锁整体迁出（game_service 兼容重导出）、`execute_planned_tools` 工具执行编排、叙事上下文组装辅助（新道具/结局/钩子后果/节点失败代价）。
- 回归：**951 passed**；分层 **PASS（11 层 / 150 模块）**；飞轮 CI 通过。
- 真实验收：`deepseek-flash`，产物 `data/golden/eval/story_agent_stage3_acceptance_20261221.json`，AI 主持新房间 action（`check.resolved`/`clue.discovered`/`node.resolved` 齐全，叙事兑现检定与线索）与人类 KP+2 玩家场景（越序拦截、`llm_kp_assist`、KP 密语隔离）均 `passed=true`。
- 细则见 `docs/memory/2026-12-21_story_agent_stage3b_acceptance.md`。

## 九、2026-12-21 追加：阶段 4 反馈迁移与拆分飞轮默认报表

- 反馈目标迁移：API/GameService 默认 `agent_type=host_agent`，前端 narration/gm/hint 改投 `host_agent`、筹备助手改投 `story_agent`；旧 `agent:kp_agent:*` 作为 `host_agent` 兼容别名读写（`by_agent["kp_agent"]` 保留别名视图，`canonical_by_agent` 防重复计数）。
- 报表默认展示拆分飞轮：`report_markdown` 顶部固定输出故事生成 Agent / 对局主持 Agent 分数、硬门槛、关键指标与反馈率；旧四档综合指标保留为历史视图。
- CI 输出 `split_flywheels` 分飞轮 decision/recommendation/rollback。
- `story_agent_split_baseline.py` 记录生成/主持模型与提示词版本，并在写入前对两类基线分别做 promote/reject/rollback 判定；全量新真实房间基线刷新待长档真实房间运行窗口执行（旧 `v4_story_*` 保留归档）。
- 真实验收：`deepseek-flash`，产物 `data/golden/eval/story_agent_stage4_acceptance_20261221.json`（新生成故事房间 100，默认反馈落 `agent:host_agent:*`、旧别名归一、拆分飞轮报告 `passed=true`）。
- 完整 8 间新真实房间复测（30×3、45×2、60×2、long×1）：故事生成分 0.853→0.872 `promote` 已刷新 `agent_story.json`；主持分 0.965→0.943（核心线索获取率 -0.067、矛盾 1→3 超阈值）`reject/rollback`，保留旧 `agent_host.json`，候选见 `data/golden/eval/agent_host_rejected_20261221.json`；细则见 `docs/memory/2026-12-21_story_4_fresh_compare.md`。
- 细则见 `docs/memory/2026-12-21_story_agent_stage4_acceptance.md`。

## 十、2026-12-21 追加需求：故事筹备横向弹窗与「调查 / 饰演」模式

### 原始需求文本（原文保留）

> 1故事筹备阶段弹窗做成横版，不要现在的一个大长条的竖版2、房主选取kp➕ai辅助模式后，感觉现在的故事耦合程度太高了，后续玩家角色进去不好调整为此我想出来一些解决方法：1在房间创建的时候添加一个选项分为（调查，饰演），前者所有玩家的角色在故事中都仅仅是调查员（这只是一个层次，不是名字叫调查员）调查员角色的背景故事和暗线默认不注入（我之前做过一个开关可以复用），简单的来讲就是并不高度参与故事推进，同样这个模式下的故事agent生成的故事也应该剥离角色，侧重于生成故事梗概，以及一个质量更高的故事,kp模式下的故事筹备agent也不应该假设一堆pr角色，而侧重叙事概述的质量。而后者则是玩家需要进入到故事中（就是现在的这种感觉）玩家角色与故事环环相扣，生成式故事中默认注入角色背景和暗线。故事筹备agent也应该按照有角色的形式来生成，但是应该在假设pr角色避免使用一些明确的，无可替代的角色，因为后续人类pr会进入。另外为筹备agent添加能够调用角色agent的能力，让pr进入的时候能够参考筹备agent创建的角色的故事和暗线。先理解，并将这段文字和你的理解放入后续演进计划中

### 一、我的理解

#### 1. 故事筹备弹窗布局
- 当前旧前端（以及 React 版）的故事筹备是右侧竖向抽屉/长条布局；
- 改为**横版弹窗**（宽大于高、横向排布，不再是一整条从上到下的竖版长条），保持故事筹备消息流、输入框、确认发布按钮可用。

#### 2. 新增房间创建选项：「调查」/「饰演」
在创建房间时增加一个玩法/叙事耦合选项（暂记 `play_mode` 或 `story_mode`），影响故事生成、故事筹备、角色注入与后续对局上下文：

**「调查」模式**
- 所有玩家角色在故事中的层次都是“调查员”（这是一个叙事角色层次，不是强制职业/名字叫“调查员”）；
- 玩家角色的背景故事与暗线**默认不注入**故事/主持上下文，复用已有的 `story_injection` 开关能力（`story_agent` / `kp` / `none`），默认应偏向不注入；
- 玩家角色不高度参与故事主线推进，故事的展开不依赖某个玩家角色的私人背景；
- 故事生成 Agent 应剥离具体玩家角色，侧重生成高质量故事梗概、事件结构与线索推进；
- KP/人类主持人模式下的故事筹备 Agent 也不假设一群 PR/玩家角色，专注叙事概述的质量。

**「饰演」模式**
- 即当前的高耦合体验：玩家角色进入故事，与故事环环相扣；
- 生成式故事**默认注入**玩家角色背景、角色钩子与暗线（复用 `story_injection` 开关）；
- 故事筹备 Agent 按“有角色”的形式生成，但假设 PR 角色时避免写死明确、无可替代的具体角色，因为后续真实人类玩家会进入；
- 为故事筹备 Agent 增加调用**角色 Agent** 的能力：由筹备 Agent 预先生成/准备可供玩家进入时参考的角色（其故事与暗线），玩家进入房间后可以参考或选用筹备阶段创建的角色故事/暗线。

### 二、后续实现需要覆盖的层面（待排期）

1. **领域与数据**
   - `RoomCreateSpec` / `Room.state_json` 增加模式字段，旧房间缺省按「饰演」（现有行为）兼容；
   - 明确模式枚举与默认值，避免在业务流程中散落硬编码分支。
2. **故事生成 Agent（L4）**
   - 调查模式：上下文剥离玩家角色/角色钩子，prompt 侧偏向高质量梗概与事件结构；
   - 饰演模式：保留玩家角色与故事关联；筹备阶段假设角色占位而非固定不可替代角色。
3. **故事筹备服务 / 筹备 Agent**
   - 调查模式：不假设 PR 角色，聚焦叙事概述质量；
   - 饰演模式：可调用角色 Agent 生成候选角色（故事 + 暗线），并保存为房间可引用的筹备角色；
   - 注意隐私边界：候选角色暗线默认只对 KP/被选中的玩家可见。
4. **角色注入开关复用**
   - 复用现有 `story_injection`（`story_agent` / `kp` / `none`），按模式设置默认注入策略，同时允许房间/玩家显式覆盖。
5. **前端（旧前端 + React 对齐）**
   - 故事筹备弹窗改为横版布局；
   - 创建房间增加「调查 / 饰演」选项；
   - 等待区支持展示/选择筹备 Agent 创建的角色及其故事/暗线参考；
   - 调查模式下等待区角色选择与注入提示相应调整。
6. **验收与测试**
   - 单元测试覆盖两种模式的上下文注入差异与旧房间兼容；
   - 真实模型验收：调查模式生成故事不含玩家角色强绑定、饰演模式默认注入；故事筹备调用角色 Agent 生成候选角色。

### 三、待确认项

- 选项的最终命名/枚举值与默认值（旧房间默认按「饰演」）；
- 调查模式下玩家是否仍可手动把 `story_injection` 改为注入（复用开关是否仅改默认值）；
- 筹备 Agent 创建的角色是自动预生成还是按需生成，是否支持多候选；
- 筹备角色故事/暗线在等待区的可见范围（KP 可见、玩家选择时查看/绑定）。

### 四、需求确认补充（2026-12-21）

1. **模式字段与默认值（解释原待确认项 1）**
   - 原问题是：创建房间的「调查 / 饰演」选项在代码/接口里用什么字段和枚举，以及没有选过的新旧房间怎么兼容。
   - 拟定内部字段 `play_mode`，枚举 `investigation`（调查）/ `roleplay`（饰演）；旧房间缺省按 `roleplay` 保持现有行为；新房间默认值待最终确认（暂按 `roleplay` 处理）。
2. **注入权限与优先级**
   - **玩家不允许修改是否注入**：前端不向普通玩家展示/开放 `story_injection` 切换，后端也拒绝普通玩家修改注入策略（不再仅靠 UI 隐藏）。
   - **权限给 KP**：人类 KP 可以决定角色背景/暗线是否注入。
   - **优先级**：存在人类 KP 时，KP 的注入设置/默认选择优先级高于「调查 / 饰演」模式带来的默认注入策略；只有无 KP（或 KP 未覆盖）时才按模式默认注入策略执行。
   - 调查模式默认不注入，饰演模式默认注入；模式只提供默认值，不覆盖 KP 的显式设置。
3. **筹备角色生成方式**
   - 现有故事筹备 Agent 已具备生成角色能力；
   - 改为**按需生成**：不自动预生成整批角色，仅在筹备/KP 请求需要时调用角色 Agent 生成候选角色（含故事与暗线）。
4. **筹备角色的可见范围**
   - 筹备区角色的**故事可见**；
   - 角色的**暗线只有在全部玩家进入准备模式（准备阶段/准备区）后，才对对应玩家可见**；
   - 暗线仅对该玩家可见，不对其他玩家公开；KP 侧可见性按既有 KP 权限保留。

### 五、2026-12-22 实现记录

- 已按本节确认口径实现 `play_mode`（`investigation`/`roleplay`，旧房间默认 `roleplay`）、模式默认注入策略与人类 KP 覆盖（普通玩家前端不展示且后端 403 拒绝，KP 支持 `default` 清除覆盖）。
- 调查模式故事生成（draft + 正式故事 + 分层 LLM）剥离玩家角色/party；饰演模式筹备提示要求占位角色可替换。
- 故事筹备 Agent 支持按需调用角色 Agent 生成候选角色（`/rooms/{id}/prep-characters/generate`），候选角色故事可见、暗线仅 KP 或全部玩家准备后对选用者可见，完整角色卡不下发；玩家可通过 `/prep-characters/{id}/select` 选用。
- 旧版与 React 的故事筹备改为横版弹窗，创建房间新增模式选择，等待区新增候选角色区与 KP 注入策略。
- 验收：全量 969 passed；分层 PASS（11 层 / 153 模块）；`deepseek-flash` 真实验收 `data/golden/eval/play_mode_acceptance_20261222.json` `passed=true`（详见 `docs/memory/2026-12-22_play_mode_story_prep_acceptance.md`）。
