# 故事质量评测与后续演进计划（2026-12-10）

> 状态：A0/A1 已落地；A2 完成元素保留/整合报告；A3 完成世界回应报告与 10 个真实探针，发现“叙事后果未落库”缺口；已补 record_world_change 与叙事后果审计，真实探针 40%/30% → 60%/50%；A4 完成配对比较、盲评导出与人类一致率工具，实际评分待做；A5 完成风格/结构、VAD 起步词典与张力评分/抽样脚本；B1 已完成驱动、连接池、四库迁移、双库测试、行动租约、事件序号行锁、备份恢复与 Job 单胜者认领。  
> 上位文档：`04_roadmap_and_engineering.md`、`37_unified_flywheel.md`、`03_persistence_layer.md`、`23_immersive_frontend_3d.md`。  
> 相关数据：`data/golden/stories/`、`data/golden/flywheel/`、`data/golden/coc/stats/`。

## 0. 结论

跑团系统的故事质量首先是**逻辑自洽、选择有意义、世界有回应**，而不是“文风好不好”。

因此评测顺序固定为：

1. **确定性结构检查**（硬门槛）；
2. **次要节点创造力与一致性**（硬门槛 + 诊断）；
3. **世界回应/氛围探针**（硬门槛 + 诊断）；
4. **LLM-as-Judge**（只做相对排序）；
5. **客观计算指标**（只做诊断与百分位）。

不采用：BLEU/ROUGE 作为故事质量门槛；LLM 绝对打分作为 CI 硬门槛；
每局都跑 100-Endings 张力探针。

## 1. 三层评测

### 1.1 结构层（P0）

| 指标 | 定义 | 建议门槛 |
| --- | --- | --- |
| 节点图可达 | 从起点可达所有关键节点 | 不可达 = 0 |
| 结局覆盖 | 所有结局有路径；必须存在 `guaranteed` | 100% |
| 必需事实召回 | 玩家可见内容中必需事实的召回率 | ≥ 0.95 |
| 路由正确 | 行动 → 意图 → 技能 → 节点/结局匹配 | 错路由 = 0 |
| 分支补偿 | 跳过节点的核心线索/关键道具可替代获取 | 核心内容缺失 = 0 |
| 后果一致 | 状态变化有因；NPC/世界时钟/延迟后果一致 | 矛盾 = 0 |
| 泄露边界 | DM/秘密/节点 ID/暗骰结果不进入玩家可见内容 | 泄露 = 0 |
| 节奏 | 45 分钟局场景拍与有效来回 | 8–12 拍，15–30 次 |
| 单回合约束 | 每行动 ≤ 1 次公开检定；每轮 ≤ 1 名相关 AI 发言 | 超标 = 0 |
| 道具/特质生命周期 | 创建、使用、过期、回滚可追溯 | 不一致 = 0 |

### 1.2 创造力层（P1）

- 注入 NPC 特质 / 道具 / 玩家创造的事实；
- 检查后续 N 回合是否保留、整合、无冲突；
- 检查 RAG 命中是否被叙事实际使用；
- 检查分支多样性是否牺牲主线。

建议门槛：注入元素整合率 ≥ 80%；冲突 = 0；跳关核心线索补偿 100%。

已落地：

```bash
python scripts/story_eval.py --room-id <id> --elements "怀表,艾达·莫罗,铜片"
python scripts/story_eval.py --golden <golden.json> --elements "怀表,艾达·莫罗"
```

输出每个元素的 mention、保留（≥2 次）、整合（叙事 + 线索/道具/结局）、
首次/末次 seq，以及 retention_rate / integration_rate。

当前限制：元素匹配是确定性文本匹配；注入机制与冲突语义审核仍待补。

### 1.3 世界回应层（P1）

“氛围”定义为**世界对玩家行动的回应是否及时、一致、合乎世界逻辑**，不是文风。

- 每模组 10 个偏离关键节点探针；
- 1 回合内出现 NPC/环境/时间/资源后果；
- 不允许“世界无视玩家”或所有偏离都回同一句提示。

建议门槛：回应率 ≥ 90%；一致性矛盾 = 0。

已落地确定性部分：

- `world_response_report(events)`：
  - 逐回合统计 NPC 回应、地图/道具变化、时间推进；
  - `responded`：有任何世界事件；
  - `meaningful`：NPC / 环境 / 时间至少一项；
  - 输出 response_rate、meaningful_rate 与逐回合明细；
- 已接入房间报告与黄金集报告；
- 真实黄金集房间 104：
  - 16 回合，9 回合有世界事件（56.2%）；
  - 8 回合有 NPC/环境/时间后果（50%）；
  - 说明“叙事有回复”不等于“世界有后果”，仍需补偏离探针。

探针已落地：

- `scripts/world_response_probe.py --mock/--real`；
- 样本：`data/golden/world_response/2026-12-10_castle_real.json`；
- 真实 `deepseek-flash` 10 个偏离行动：
  - 确定性“有世界事件” 4/10（40%）；
  - “有意义后果” 3/10（30%）。

但逐条阅读 GM 叙事发现：多条叙事写出了世界后果（窗外提灯、窗户被打开、
登记册被撕、排水沟里的声音与凹痕），却没有对应事件落库。

结论：**世界回应不能只看事件比例**；故事 Agent 需要把叙事里已经发生的
世界变化通过工具写入状态，A4 的 LLM Judge 也要检查“叙事后果是否落库”。

已补守秘人原则：

> 世界变化要落库：叙事中出现的持久世界变化（门被打开、灯被移动、
> NPC 改变位置、物品被拿走、时间推进）必须在同一回合调用对应工具写入状态。

真实模型复测 10 个探针：

```text
response_rate 0.4
meaningful_rate 0.3
```

结果与补原则前相同，说明**只靠 prompt 不足**。

已补两项机制：

1. `record_world_change` 工具：
   - 记录持久世界变化（门/窗/灯/NPC/物品/时间）；
   - 写入 `world_changes` 状态与 `world.change` 事件；
   - 不改变检定/节点。
2. 叙事后果审计 `WorldChangeAuditService`：
   - 每回合叙事完成后，用一次小模型调用提取“已发生、可观察、会持续”的变化；
   - 只提取世界变化，不提取情绪/氛围/内心/规则数值；
   - 最多 3 条，结果在第 6 步同一事务落库；
   - 可通过 `WORLD_CHANGE_AUDIT_ENABLED=false` 关闭。

真实模型复测 10 个探针：

```text
response_rate 0.4 → 0.6
meaningful_rate 0.3 → 0.5
```

仍有提升空间，但已经能抓到“窗户水汽被擦开”“新鲜脚印”“铁栅旁的人形”
等叙事后果并落库。

### 1.4 LLM-as-Judge（P2）

维度：连贯性、一致性、相关性/指令遵循、吸引力、共情、惊喜感、
复杂性、角色发展、世界构建与氛围。

- 配对比较优先于绝对打分；
- 盲评、随机 A/B；
- 裁判只看玩家可见内容；
- 20–30 个样本做人类校准；
- 只用于版本/模型相对排序，不做 CI 硬门槛。

已落地：

- `app/application/story_judge_service.py`：
  - 9 个维度：连贯性、一致性、相关性、吸引力、共情、惊喜感、
    复杂性、角色发展、世界与氛围；
  - `judge_pairwise(..., balanced=True)` 双向调用，抵消位置偏差；
  - 只接收玩家可见内容（action / narration / AI chat），不传 DM/检查/节点 ID；
  - `aggregate_verdicts` 统计维度 A/B/tie。
- `scripts/story_judge.py --a <story> --b <story>`：
  - 真实模型配对比较；
  - 输出 `story_judge.v1` 报告。

人类校准工具已落地：

```bash
python scripts/judge_calibration.py \
  --export data/golden/judge/pairs.json \
  --out data/golden/judge/session-20261210 --seed 7

# 两名评审填写 ratings.csv 后
python scripts/judge_calibration.py --score <session>
python scripts/judge_calibration.py --score <session> --with-llm
```

- 导出随机 A/B 盲评包，真实顺序只写 `mapping.json`；
- 统计评审两两一致率与 LLM vs 人类一致率；
- 说明见 `data/golden/judge/README.md`。

判定建议：

- 人类一致率 < 0.6：先修 rubric/样本；
- LLM vs 人类 ≥ 0.7：可用于版本相对排序；
- Judge 仍不做发布硬门槛。

仍待：

- 20–30 个样本的实际人类评分；
- 多裁判/多模型一致性统计；
- 与发布候选版本的 A/B 流程。

### 1.5 客观探针（P2）

| 指标 | 用途 | 采用方式 |
| --- | --- | --- |
| VAD 情感弧线 | 检测平坦叙事 | 诊断 |
| 100-Endings 张力 | 测结局可预测性 | 抽样 |
| 句法/角色出场/场景衔接 | 风格结构对照 | 诊断 |
| BLEU/ROUGE | 不适合开放叙事 | 不采用 |

已落地风格/结构报告：

- `style_report(events, run_sheet)`：
  - 叙事条数、平均/ P95 / 最大长度；
  - 玩家行动平均长度；
  - 对白字符占比；
  - NPC 名字提及次数；
  - 每行动检定数；
  - 场景切换次数与结局长度。
- 已接入房间报告与黄金集报告。

黄金集 104 实测：

```text
叙事 17 条，平均 188.4 字，P95 256 字
对白占比 2.4%
每行动检定 1.12 次
场景切换 2 次
结局摘要 23 字
```

VAD 情感弧线：

- `app/content/eval/vad_zh.json` 起步词典（非 NRC-VAD 完整映射）；
- `vad_arc_report` 输出逐场景 valence/arousal、覆盖率、arousal_std、flat、
  high_valence_low_arousal_rate；
- 黄金集 104：覆盖 30.6%，mean_valence -0.108，mean_arousal 0.292，
  arousal_std 0.037（判为 flat）；结论需结合词典覆盖率看，不能单独下结论。

100-Endings 张力探针：

- `tension_probe_score(actual, predictions)` 用字符二元组重合度计算命中率与张力；
- `scripts/tension_probe.py --scene --actual --samples` 抽样调用模型；
- 默认 20 次，完整 100 次需显式指定；只做诊断。

## 2. 报告契约 `story_eval.v1`

```json
{
  "schema_version": "story_eval.v1",
  "kind": "room | module_graph | golden",
  "observed": {
    "actions": 0,
    "public_checks": 0,
    "hidden_checks": 0,
    "checks_per_turn": [],
    "ai_messages_per_narrative": [],
    "visible_tool_errors": 0,
    "required_fact_recall_avg": null,
    "unresolved_nodes": [],
    "node_path": [],
    "ending": {}
  },
  "graph": {},
  "gates": {},
  "failed_gates": [],
  "status": "pass | warn | fail"
}
```

当前实现：

- `app/application/story_eval_service.py`：
  - `module_graph_report(run_sheet)`；
  - `room_report(room_id)`；
  - `golden_report(golden)`。
- `scripts/story_eval.py`：
  - `--room-id` / `--module-id` / `--golden`；
  - `--strict` 供 CI 使用。

## 3. 已有数据

- `data/golden/stories/the_sleepless_castle_room104.json`：
  - 真实 `deepseek-flash` 一局，16 次行动，`ending_cost`；
  - 历史偏差：一回合最多 2 次检定、每轮最多 6 条 AI 发言、`kn_02` 未解决；
  - `review` 记录逐回合叙事兑现评价。
- `data/golden/flywheel/`：Mock / 真实模型飞轮基线；
- `data/golden/coc/stats/`：真实跑团结构统计。

## 4. 后续演进计划 v2

### 轨道 A：故事质量与评测

| 阶段 | 时间 | 目标 | 验收 |
| --- | --- | --- | --- |
| A0 评测契约 | 第 1 周（已完成） | `story_eval.v1`、模块/房间/黄金集报告 | 报告可生成 |
| A1 结构硬门槛 | 第 2–3 周 | 图可达、结局覆盖、事实召回、路由、泄露、节奏、道具进入 CI | 0 死锁、0 泄露、召回 ≥0.95；每行动 ≤1 检定、每轮 ≤1 AI |
| A2 次要节点创造力 | 第 4 周 | 注入 NPC 特质/道具/玩家事实，测保留、整合、冲突 | 整合率 ≥80%，冲突 0 |
| A3 世界回应/氛围 | 第 4–5 周 | 10 个偏离探针；NPC/环境回应与延迟后果 | 回应率 ≥90%，矛盾 0 |
| A4 LLM Judge | 第 5–6 周 | 维度 rubric、配对比较、人类校准 | 20–30 样本校准，仅做相对排序 |
| A5 客观探针 | 第 6–7 周 | VAD 弧线、抽样张力探针、风格指标 | 与真实跑团语料对照，形成百分位报告 |

### 轨道 B：生产化与多人体验（并行）

| 阶段 | 时间 | 目标 | 验收 |
| --- | --- | --- | --- |
| B1 MySQL + 并发 | 第 2–3 周 | 驱动、连接池、迁移默认值、四库、行锁/原子事件序号 | `03` §8 清单通过；多实例不丢动作、不重号 |
| B2 多人信息结构 | 第 5–6 周 | 玩家→GM 私密行动、桌聊 UI、AI 提议采纳/跳过 | 私密隔离；桌聊不触发 GM；AI 每轮 ≤1 |
| B3 故事节奏调优 | 第 4–5 周 | 45 分钟节拍、分支补偿、结局准备度 | 15–30 次来回、8–12 拍；核心线索不丢 |
| B4 3D 资产化 | 第 8 周后 | Three.js/资产/按场景加载 | 保留 2D 回退、隐私与性能验收 |

### 优先级

1. A1 结构硬门槛；
2. B1 MySQL/并发（并行）；
3. A2/A3 次要节点与世界回应；
4. A4/A5 Judge 与客观探针；
5. B2 多人信息结构；
6. B3 节奏调优；
7. B4 3D 资产化。

## 5. 明确不做

- 不用 BLEU/ROUGE 做故事质量门槛；
- 不用 LLM 绝对打分阻断发布；
- 不做跨规则账号资产、世界线启用、知识图谱、网格 VTT；
- 3D 不反向修改规则与状态层。
