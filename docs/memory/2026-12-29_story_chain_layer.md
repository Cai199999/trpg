# 故事链路层（StoryChain）首版实施与真实验收（2026-12-29）

> 目标：把故事链路做成独立层次；生成式故事开局完成一条基线链；主持 Agent 根据玩家交互
> 判定触发新故事链路事件；新链 Agent 直接根据必要信息生成后续链路（不分段），可迭代与嵌套；
> 保留临时链路承接即时回合；生成异步执行并沿用故事质量审查；玩法模式决定角色信息对 LLM
> 的可见性，不可见时全程不可见。

## 实现

- `app/domain/story_chain.py`：链存储 `story_chains`，根链基线 `chain_root`（记录
  `play_mode/role_visibility_policy/node_ids/ending_ids/quality_report`）、持久/临时子链、
  `parent_chain_id/root_chain_id/depth`、触发信息、归档、链树与视图/上下文投影；
  子链继承父链玩法模式与可见性，不可扩大可见性。
- `app/domain/play_mode.py`：`character_visibility_policy/character_for_llm/
  character_hidden_terms`；调查模式或隐藏注入策略下移除背景/钩子/暗线。
- `app/application/context_service.py`：主持上下文按玩法模式统一投影角色信息；
  `world.story_chain` 注入链树上下文；`story_chains` 不进入 LLM state。
- `app/application/dynamic_branch_service.py`：快照升级 v3，注入 `play_mode`、
  `play_mode_guidance`、`character_info`（不可见时 `included=false` 且不序列化）、
  `story_chain` 链树、父链/已有节点/归档与受控事实；新链提示词明确“直接生成、不分段”、
  模式可见性约束与链一致性约束。
- `app/tools/registry.py`：新走向物化创建/更新链记录、质量候选校验（占位/泄密/不可见角色/
  字段完整）、嵌套挂起父分支与父链、收束复用 `branch_eval` 生成链级质量报告；
  新工具 `propose_story_chain`（校验后入队 `AgentJob`，立即返回 queued）。
- `app/application/story_chain_quality_service.py`：候选确定性门禁 + 收束质量报告。
- `app/application/story_chain_job_service.py` + `agent_job_service.py`：异步任务
  `story_chain_generate`，成功激活并写 `story.chain.ready`，失败显式 `failed`。
- `app/application/game_service.py`：基线根链登记、嵌套 fork 允许（active 新走向节点上）、
  回滚更新链状态并恢复父链、异步生成入口 `generate_story_chain_job`、前端链视图投影。
- 规则集（CoC/DnD/自定义）新增 `propose_story_chain` 工具；GM 提示词指导主持触发与模式可见性；
  双前端显示“新故事链路异步生成中”。
- 配置：`story_chain_max_depth=4`、`story_chain_max_chains=24`、
  `story_chain_quality_llm_enabled=false`（可开启 rubric LLM）。

## 测试与验收

- 新增 `tests/test_story_chain.py`（8 项）覆盖链树继承/深度上限、模式可见性与主持上下文、
  占位/隐藏角色泄漏阻断、基线根链登记、fork 链生命周期/嵌套回滚/质量报告、占位候选阻断事件、
  主持触发异步入队+Worker 激活、失败显式标记。
- 全量测试 **1115 passed**；`scripts/layers.py check` PASS（11 层 / 180 模块）；双前端构建与 `tsc` 通过。
- 真实模型 `deepseek-flash` 验收（`scripts/story_chain_acceptance.py`）：
  `data/golden/eval/story_chain_acceptance_20261229.json` passed=true：
  - 调查房间：基线根链 `play_mode=investigation`、`role_visibility_policy=hidden`，
    角色钩子未进入故事正史/premise；
  - 饰演房间：基线根链 `roleplay/visible`；主持 `propose_story_chain` 入队后 Worker 真实生成
    新链「分岔：旧码头的灯油味」（`chain__1`，父 `chain_root`，depth=1，3 节点，3 条受控事实，
    质量通过）；2 个真实行动回合继续推进；嵌套子链 `chain__2`（depth=2）创建后回滚，
    父链恢复 `active`；收束为新结局「终局：潮满封渠，灯油账冷」，链级质量报告 `passed=true`
    （`branch_rubric.v2`），`case_facts` 与正史线索数量未变，`branch_agent` 用量入账。

## 并入测试/质量中台（2026-12-29 追加）

- 新增 `app/application/story_chain_eval_platform.py`：
  `evaluate_story_chain_bundle` 复用、`evaluate_bundle` / `evaluate_room_chain` /
  `record_evaluation` / `list_evaluations` / `get_evaluation` / `summary`；
  评测记录写 `story_chain_evaluation`（迁移 0037）并可追溯房间、链、父链、深度、玩法模式、
  可见性策略、通过状态、rubric 分数与硬门槛失败码。
- 新子中台 `story_chain_evaluation`（故事链路测评中台）注册进质量中台：
  - `POST /api/v1/quality-platform/story-chain-evaluations`
  - `GET /api/v1/quality-platform/story-chain-evaluations`
  - `GET /api/v1/quality-platform/story-chain-evaluations/{id}`
  - `POST /api/v1/quality-platform/story-chain-evaluations/rooms/{id}`
  - `/quality-platform/summary` 增加 `story_chain_evaluations` 汇总；
  - `/quality-platform` 页面新增故事链路测评中台区块（汇总指标与最近评测表）。
- 运行时自动入库：生成式故事开局根链质量报告（mode=baseline）与运行期新链收束质量报告
  （mode=ending，source=runtime）自动写入中台；LLM rubric 调用仍走 `llm_usage_record`
  （purpose=branch_eval）。

## 新故事链路生成开关（2026-12-29 追加）

- 房间设置 `state.settings.story_chain_enabled`：预设故事默认关闭，生成式故事默认开启；
  `GET/PUT /api/v1/rooms/{id}/settings` 读写；房主可在旧前端“房间设置”弹窗与 React
  房间设置卡切换。
- 关闭时拦截 `POST /branches/fork`、主持 `propose_story_chain`、异步生成任务与新链物化；
  `return` 临时分支与已存在活动链的收束/回滚不受影响；生成式故事开局关闭时不登记基线根链。
- 上下文 `world.story_chain.enabled`、分支快照 `story_chain.enabled` 与视图
  `state.story_chain_enabled` 同步；双前端禁用“开启新走向”并提示。
- 修复 `_finalize_generated_story` 未保留 `settings` 导致设置丢失的问题。

## 测评闭环推进（2026-12-29 追加）

- 在线覆盖：分支评测默认在真实模型可用时启用 rubric；新链候选失败、回滚与异步失败
  自动写入 `story_chain_evaluation`（source=`runtime_generation`/`runtime_rollback`/
  `runtime_failed`）；中止链不强制收束结局，其他硬门槛保留。
- 飞轮：`story_chain_quality_metrics()` 汇总测试中台评测与 `branch_agent`/`branch_eval`
  用量；飞轮 summary、markdown 报告新增章节；`flywheel_ci.py` 增加样本>=5 且
  pass_rate<0.8 阻断门禁。
- 经验闭环：失败评测自动沉淀 `candidate` 脱敏经验卡（数据模板映射，按指纹去重并累计
  occurrences），仍需人工/回归 rollout；A/B 与自动调优尚未实现。

## 测评闭环第二轮（2026-12-29 追加）

- 其他测评实时化：KP OOC/A2A 从事件、角色 Agent 从 trace 表、道具 Agent 从用量账本取实时指标，
  文件产物仅作回退；来源标记 live。
- 经验自动验证：失败评测经验出现次数>=3 自动 candidate→validated；新增
  `/experiences/auto-promote`；新增 A/B 稳定分桶与 `ab-compare` 实验接口。
- 非叙事维度：新增 `/quality-platform/non-narrative-evaluations`（规则/多人/UI E2E/性能）
  并汇总进 summary 与中台页面；性能 p95 超过阈值告警。
- 运行时 rubric 默认开启（可用 `STORY_CHAIN_QUALITY_LLM_ENABLED=false` 关闭）。

## 测评闭环第三轮（2026-12-29 追加）

- KP 辅助 live 指标（gm.assist + interaction_event）；UI E2E 自动运行入口
  `/quality-platform/e2e/run` 与 `ui_e2e_service`（默认 mock 独立库）；非叙事中台读取
  `data/e2e/modes_*.json`。
- 自动调优 `quality_tuning_service`：analyze 输出经验/提示词/平台建议；apply 安全应用
  经验卡验证/激活/退役（基于出现次数与配对归因贡献），不改代码提示词/模型。

## 测评闭环第四轮（2026-12-29 追加）

- 真实浏览器冒烟：`scripts/ui_browser_smoke.cjs` + `POST /quality-platform/e2e/browser-smoke`；
  playwright-core + 本地 Chromium 检查 Portal 首页、中台区块、移动端溢出与交互按钮。
- 周期任务：`scripts/quality_cycle.py`（调优分析/安全应用、非叙事、可选 mock E2E/浏览器冒烟、
  `--strict`）；CI 增加 Quality platform cycle 与 schedule 下的 mock E2E 步骤。
- 经验 active 自动进入生成提示词约束；代码级提示词/模型变更仍需人工评审。

## 测评闭环第五轮（2026-12-29 追加）

- 浏览器冒烟升级为完整交互：demo 登录、自定义模式、创建生成式房间、房间设置中
  新故事链路开关默认开启并可切换保存；`UI_SMOKE_FULL=0` 可只跑页面级检查。
- CI 定时任务增加条件式浏览器冒烟步骤（无本地 Chromium 时显式跳过）。

## 浏览器依赖安装（2026-12-29 追加）

- 根 devDependencies 增加 playwright-core@1.65.0，Chromium 通过
  `npx playwright-core install chromium` 安装；冒烟脚本动态解析浏览器路径。
- CI 自动安装 Node/Playwright/Chromium 并启动 uvicorn 运行完整浏览器冒烟，不再依赖
  本地预装或条件跳过。

## P0 推进（2026-12-29 追加）

- A/B 运行时：按房间稳定分桶，B 组约束进入分层故事生成与动态分支/新链提示词，质量报告与
  测试中台按实验变体汇总；房间视图隐藏约束原文。
- 收束前硬门禁：新链结局写入前预校验，失败明确拒绝并记录 precheck 评测，可重试。
- 异步任务治理：自动替换旧待生成链、玩家取消接口、超时失败、最大尝试次数与 Token 预留清理。
- 真实模型复测通过（rubric 默认开启，branch_eval 1 次真实调用），验收 JSON 已刷新。

## 测试标准 v1（2026-12-29 追加）

- 测试隔离：关闭异步标题 Agent、清理 story_chain_evaluation 跨用例污染；rubric 失败关闭；
  评测阈值配置化并写入报告；故事链路飞轮按 30 天窗口与 completion 阶段计算发布通过率；
  基线 60 天过期检查与最小样本告警；经验归因至少 2 条且阈值 0.25、A/B 每组至少 4 样本；
  CI 增加双前端构建与类型检查。
