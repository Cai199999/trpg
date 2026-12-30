# 14.8C 基于 RAG 日志的召回增强闭环（2026-12-30）

> 对应演进计划 14.8.3。目标：基于 14.8A 脱敏检索日志与标注评测集，离线诊断低召回/
> 未注入/未使用，比较检索 profile 的 Recall@K/Precision/MRR，并以 RAG on/off 配对真实
> 房间对照质量/成本；默认检索配置只在门禁通过并显式应用后才改变，不在线按单条日志调参。

## 1. 离线日志分析

新增 `app/domain/rag_tuning.py`（`rag_tuning.v1`）：

- `analyze_logs(logs)`：
  - 统计 `hit_zero / injected_zero / used_zero / dedupe_saturated` 与比例；
  - 回指查询 `reference.total / low_recall / low_recall_rate`；
  - `by_phase / by_scope / by_source / by_event_type` 分布与低召回原因计数；
  - `low_recall_queries` 输出脱敏规范化查询（查询本身已脱敏）、日志 ID、计数与原因
    （`hit_miss / dedupe_saturated / injected_zero / used_zero`），不输出候选原文。
- 脚本 `scripts/rag_tune.py`：`--analyze`（可读 DB 日志或 `--logs-file` 离线文件）、
  `--compare`（标注集 + profile 列表）、`--json-out`。

## 2. 检索调优 profile（数据驱动，默认基线不变）

- `TUNING_PROFILES` 数据表定义：
  - `baseline`：与既有检索公式完全一致（空权重、phrase bonus 5、single_char min 2、无覆盖）；
  - `narrative_clue_boost`：叙事/线索/NPC 事件加权（narrative 1.25 / clue 1.35 /
    npc 1.15 / action 0.85 / system 0.9），关键词来源 1.05、single_char 0.9；
  - `reference_recent_focus`：回指查询强化 recent（1.15）与叙事（1.15），recent_quota=3。
- `RetrievalService` 读取 profile（构造参数或 `RAG_RETRIEVAL_PROFILE`，默认 baseline，
  未知 profile 回退 baseline）：
  - 关键词/BM25 权重、phrase bonus、事件类型权重、来源权重、单字兜底阈值/权重、
    recent 配额均从 profile 读取；基线字段与旧公式逐项等价；
  - 新增 `retrieval_enabled` 总开关（默认 true，仅用于 RAG on/off 对照/A-B，不改变默认）；
  - 检索结果增加 `tuning_profile` 观测字段；关闭时返回空检索并标记 `disabled=true`。
- 离线候选重排 `apply_profile_to_candidates`：按已存候选 source/type 权重重算分数并
  重新排名（确定、可复现，不读候选原文）。

## 3. 离线 profile 比较与门禁

- `compare_profiles(logs, eval_set, profiles)`：
  - 对每个 profile 重排日志候选，复用 14.8A `evaluate_eval_set` 计算
    Recall@K / Precision@K / MRR / 注入召回 / 使用召回；
  - 与 baseline 计算 delta、`no_regression`（三项指标均不下降）与 `improved`（至少一项上升）；
  - 仅在存在标注用例、且候选 profile 全面不回归并至少一项提升时 `gate_ok=true` 并给出
    `recommended_profile`；否则保持 baseline；
  - 始终返回 `default_profile_unchanged=true`，不自动改默认配置。
- 可重复性：纯函数输入相同日志/评测集/profile 输出完全一致。

## 4. 自动测试

新增 `tests/test_rag_tuning.py` 5 项：

1. profile 合并/未知回退、候选重排确定性且不修改输入；
2. 日志分析识别 hit_miss / dedupe_saturated / used_zero / 回指低召回，输出不含秘密；
3. profile 比较可重复、指标提升时推荐候选且无回归；无标注用例时保持 baseline；
4. RetrievalService profile 改排序（action vs narrative 同分重排）、默认 baseline 不变、
   `retrieval_enabled=false` 返回空检索并标记 disabled；
5. `scripts/rag_tune.py` 离线 analyze + compare CLI 可运行并写报告。

门禁：

- 全量 MySQL 随机顺序 + 覆盖率门禁：**1178 passed / 行覆盖率 86.76%**；
- `scripts/layers.py check`：PASS（11 层 / 194 模块）。

## 5. 真实模型验收（`deepseek-flash`）

- 脚本 `scripts/rag_tuning_acceptance.py` 产出
  `data/golden/eval/rag_tuning_acceptance_20261230.json`：**passed=true**；
- RAG on/off 配对 2 对（4 间 60 分钟「退潮电台」真实房间，各 4 轮行动，
  同一模组/模型/行动序列）：
  - 质量指标（off → on 均值）：
    - `required_fact_recall_avg` 0.4 → 0.3（2 对房间小样本波动，门禁容差 0.15 内）；
    - `core_clue_acquisition_rate` 0.1 → 0.1；
    - `conclusion_formation_rate` 1.0 → 1.0；
    - `contradictions` 0 → 0；无 `llm.fallback`；
  - RAG 观测（off → on）：`rag_hits` 0 → 6.5、`rag_injected` 0 → 0.5、
    `rag_used` 0 → 0.5；日志数量/命中/注入/使用均入库；
  - 成本/延迟（off → on）：`total_tokens` 121,658.5 → 123,751.5（+1.7%），
    平均行动耗时 14,803.5ms → 15,430.6ms（+4.2%），在容差内；
  - 真实房间日志分析（on 房间 18 条日志）：`hit_zero=6`（33.3%）、
    `injected_zero=15`（83.3%，其中 `dedupe_saturated=9`）、回指查询 4 条全部
    低召回/被去重；来源分布 `keyword=5 / recent=8 / single_char=15`。
- 固定标注检索集 `data/golden/rag_eval/rag_tuning_labeled_set.json` 离线比较：
  - baseline `Recall@K=1.0 / Precision@K=0.667 / MRR=0.5`；
  - `narrative_clue_boost` 与 `reference_recent_focus` 均 `MRR=1.0`
    （delta +0.5，Recall/Precision 不回归），`gate_ok=true`，推荐
    `reference_recent_focus`（相同指标下排序）；
  - 比较重复执行结果完全一致，`default_profile_unchanged=true`（不自动改默认配置）。
- 说明：真实 RAG on/off 为 2 对初始样本，后续可继续在额度窗口补样本；profile
  默认保持 baseline，待更多真实对照确认后再显式切换。首次真实房间全部完成后因报告
  汇总字段错误，使用 `--reuse-rooms 1,2,3,4` 复用同一批真实房间结果重算产物（未重新
  调用模型，产物内含 `reused_rooms` 记录）。
