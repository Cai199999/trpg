# 2026-12-17 四档故事飞轮与 Agent 基线 P0 验收记录

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md` 第二节 P0。  
> 模型：OpenAI 兼容接口 `openai_compatible` / `deepseek-flash` / effort=`low`（真实模型，未使用 mock）。  
> 约定：每个房间使用独立子进程、独立新 SQLite 库，不复用历史房间；mock 仅用于链路测试，产物不进入 `data/golden`。

## 一、新增与修复

### 新增脚本
- `scripts/story_tier_baseline.py`
  - 支持 `--tier story_30|story_45|story_60|story_long --rooms N --out ...`；
  - 每房间独立新库、新生成故事；
  - 自动行动按当前节点标题生成，终局节点从 `available_ending_choices` 选择当前可用路线；
  - 输出 `summary`（v4 深度/规划/审查/伏笔/协同/Agent 记分卡）、`hard_flywheel`、`promotion`、`failure_attribution`；
  - 已存在同档基线时先做同档阈值比较，只有 `promotion=promote` 才更新基线，否则写 `_rejected`；
  - 遇到真实模型 `llm.fallback` / `turn.invalid` / `quota` 立即标记失败，不再把无效回合当普通回合跑满上限。
- `scripts/agent_flywheel_baseline.py`
  - `--agent kp_agent`：复用四档基线房间按 Agent 独立切分；
  - `--agent ai_player_agent`：新房间 + AI 同伴提议流程，输出提议接受率、处理率、AI 发言数、反馈与角色一致性诊断占位；
  - 两个 Agent 子飞轮独立输出、独立比较与晋升，不合并为总分。
- `app/domain/story_flywheel.py`
  - 新增 `agent_hard_passed` / `compare_agent_to_baseline` / `agent_promotion_decision`。

### 真实房间验证中修复的问题
1. **AI 提议状态无法落库**
   - `accept_ai_proposal` / `reject_ai_proposal` 原地修改了 JSON 列里的嵌套 proposal dict，
     SQLAlchemy 检测不到变化导致状态停留在 `proposed`；
   - 修复为 `copy.deepcopy` 后整体回写，并补测试断言 accepted/rejected 持久化。
2. **玩家可见事件泄露内部节点 id**
   - `world.change.zone_id` 被模型填成关键节点 id（如 `kn_02`）时，归一化为节点所在 `scene_id`；
   - 世界时钟 `state.changed` 的 `pacing_beat` / `critical_failure_cost` 事件 payload 不再暴露内部 `node_id`；
   - 新增归一化单元测试与回归验证。
3. **单房间 CLI 对比档位基线误报回归**
   - `scripts/story_flywheel.py` 单房间指标补齐 `completion_rate` / `ending_rate` 后再与档位汇总基线比较；
   - 四档真实房间逐档运行 `scripts/story_flywheel.py --tier ... --baseline ...` 均返回 `promote`、`regression=false`、退出码 0。

## 二、P0-1 四档真实基线结果

| 档位 | 房间数 | 完成率 | 结局分布 | 必需事实召回 | 线索可见性 | 审查 | 泄露 | 超期伏笔 | 硬门槛 | 晋升 | 文件 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `story_30` | 3 | 100% | `ending_escape`×3 | 1.0 | 1.0 | ok，error 0 / warning 0 | 0 | 3（unresolved 0.25） | pass | promote，score 1.0 | `data/golden/flywheel/v4_story_30.json` |
| `story_45` | 2 | 100% | `ending_escape`×2 | 1.0 | 1.0 | ok，error 0 / warning 0 | 0 | 2 | pass | promote，score 1.0 | `data/golden/flywheel/v4_story_45.json` |
| `story_60` | 2 | 100% | `ending_escape`×2 | 1.0 | 1.0 | ok，error 0 / warning 2 | 0 | 2 | pass | promote，score 1.0 | `data/golden/flywheel/v4_story_60.json` |
| `story_long` | 1 | 100% | `ending_escape`×1 | 1.0 | 1.0 | ok，error 0 / warning 1 | 0 | 1 | pass | promote，score 1.0 | `data/golden/flywheel/v4_story_long.json` |

补充关键指标：
- 四档均 `story_planning_consistency_ok=true`、`story_event_graph_orphans=0`、
  `story_depth_profile_complete_rate=1.0`、`errors=0`、`tool_failures=0`、`llm_fallbacks=0`；
- 房间/回合数：30 档 8/8/6 回合，45 档 18/20 回合，60 档 24/26 回合，长档 22 回合；
- token 消耗：30 档 719,203；45 档 1,778,986；60 档 2,638,445；长档 1,004,171；
- 核心线索获取率：30 档 0.689、45 档 0.784、60 档 0.655、长档 0.846；
- 逐回合检查了全部真实房间的 GM 叙事：均为连贯的海洋/调查/黑暗风格调查叙事与结局收束，未出现空正文、模板回退或提前泄露秘密。

已知基线特征（后续优化目标，不是造假）：
- 自动行动以调查/推进为主，未显式提交结论，因此 `conclusion_formation_rate=0`；
- 自动到终局时统一选取首条可用路线，本批均为 `ending_escape`；
- 四档均有 `foreshadowing.overdue` warning，60/长档有生成后审查 warning。

## 三、P0-2 Agent 独立基线结果

### KP Agent：`data/golden/flywheel/agent_kp.json`
- 样本：8 个真实房间（四档基线全部房间按 Agent 切分）；
- `story_review_ok_rate=1.0`、`story_review_error_count=0`、`story_review_warning_count=3`；
- `required_fact_recall_avg=1.0`、`clue_source_visibility_avg=1.0`；
- `leaks_total=0`、`tool_failures=0`、`errors=0`、`score_avg=1.0`；
- `gm_assist_queries=0`、反馈样本 0：自动基线未产出 GM 辅助与真人赞踩样本，字段如实保留为 `null`，未伪造。

### AI 玩家 Agent：`data/golden/flywheel/agent_ai_player.json`
- 样本：1 个真实新房间（生成式 CoC 故事，含 AI 同伴“艾达·莫罗”），6 回合到达结局；
- 提议：5 条，接受 3 / 跳过 2 / 未处理 0，`acceptance_rate=0.6`、`resolution_rate=1.0`；
- `ai_player_messages=6`、`ai_proposal_messages=5`；
- `leaks_total=0`、`errors=0`、`story_review_error_count=0`、`score_avg=0.825`；
- `tool_failures=1`：来源为检定失败后工具返回“检定失败，本轮不能获得新线索”，不是接口异常；
- 反馈 `helpful_rate=null`（无真人赞踩样本）；`role_consistency_diagnosis.status=not_collected`（自动基线未采集人工/LLM 诊断，待人工抽检补录）；
- 逐回合检查了 GM 叙事与 5 条 AI 提议：提议均以角色口吻提出、只建议不越权执行，采纳/跳过事件与叙事衔接正常。

## 四、失败与复测记录

- 首次并发运行 45/60/AI 玩家基线时，DeepSeek 接口返回 `402 Payment Required`（额度不足），
  导致部分房间出现 `turn.invalid` / `llm.fallback`，相关运行未作为基线：
  - `story_45` 当时仅 1/2 房间完成，复核后丢弃；
  - `story_60` 与 AI 玩家运行被拒绝，原 `_rejected` 记录移入 `data/eval/` 留档；
- 接口恢复后按顺序重跑：45 档 2/2、60 档 2/2、AI 玩家 1/1 全部通过；
- 基线脚本已加入真实失败快速识别，避免再次把额度错误跑成空转回合。

## 五、回归与验收结论

- 全量测试：**878 passed**；
- 分层检查：`layers.py check` **PASS**（11 层 / 133 app 模块 / 0 未归属）；
- 四档真实基线全部 `hard_flywheel_passed=true` 且 `promotion=promote`；
- KP / AI 玩家两个 Agent 子飞轮独立输出、独立比较/晋升基线，满足 P0 验收；
- 未执行 `git push`，等待用户确认。
