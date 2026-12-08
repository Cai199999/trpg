# 统一飞轮：房间质量 + 角色 Agent + 成本延迟

> 版本：v0.3.20  
> 更新：2026-12-08  
> 状态：已实现  
> 关联：`04_roadmap_and_engineering.md`、`33_character_agent_stability.md`、`36_deepseek_v4_integration.md`

## 1. 结论

一次飞轮运行同时产出：

- 房间质量：完成率、结局率、锚点命中、必需事实召回、矛盾/拦截、泄露；
- 角色 Agent 稳定性：model 占比、2–3 签名技能、姓名、职业匹配、失败数；
- 成本与延迟：LLM 调用数、prompt/completion/total tokens、
  LLM 单次平均延迟、玩家行动平均延迟。

角色 Agent 采样不再依赖“另起一个 HTTP 服务再跑脚本”，
而是与飞轮共用 `sample_cases(ask)`：`ask` 可以是 HTTP，也可以是
进程内 `CharacterAgentService.chat`。两条路径指标口径一致。

## 2. 结构

```text
app/application/character_agent_eval.py
  ├─ sample_cases(cases, repeats, ask)   # 采样循环（多轮历史）
  ├─ _sample_row / summarize_rows        # 指标口径
  └─ compare_stability                   # 基线比较

scripts/character_agent_stability.py
  └─ ask = HTTP /me/characters/chat + trace

scripts/flywheel_baseline.py
  ├─ EvalRunner（房间飞轮）
  └─ _run_character_agent → ask = CharacterAgentService.chat
```

## 3. 命令

```bash
# 房间飞轮 + 角色 Agent（真实模型）
python scripts/flywheel_baseline.py --scenario coc --repeats 3 \
  --real --model deepseek-v4-pro --effort low \
  --character-agent --character-repeats 1 \
  --out data/golden/flywheel/coc_v4_pro_baseline.json

# 只跑角色 Agent（需要 8901 服务）
python scripts/character_agent_stability.py --repeats 1 \
  --baseline data/golden/character_agent/baseline.json
```

参数：

- `--repeats`：房间局数；真实模型建议 3；
- `--max-extra-turns`：固定动作耗尽后的续接上限，默认 6；
- `--character-repeats`：角色用例重复次数，默认 1，避免与房间重复相乘；
- `--character-baseline`：角色 Agent 基线，提供后做回归比较；
- `--real`：读取 `.env` 真实模型；默认强制 Mock 保证可复现。

### 长局场景

`coc_long` 是同一模组的 13 动作长局（约 12 回合），用于：

- 让历史超出最近消息窗口，验证 RAG 真正注入；
- 观察 flash 在长局中的稳定性与工具调用质量；
- 生成 Mock 基线 `data/golden/flywheel/coc_long_baseline.json`。

```bash
python scripts/flywheel_baseline.py --scenario coc_long --repeats 2 \
  --out data/golden/flywheel/coc_long_baseline.json
```

真实 flash 验证（1 局）：修复节点相关性后完成率从 0% → 100%，
RAG 17 命中 / 3 注入 / 2 使用，9 回合完成。详见
`40_node_relevance.md`。

### 自适应收尾

固定 6 条动作是“预期主路径”。真实模型可能先处理旁支或换了顺序，
动作耗尽时不再只发两次泛化“继续”，而是：

1. 读取房间 `current_node_id`；
2. 从 run sheet 找到该节点标题；
3. 发送“我继续调查并处理「节点标题」”；
4. 最多重复 `--max-extra-turns` 次，直到结局或上限。

房间报告新增 `extra_turns`，飞轮汇总展示“自适应收尾回合”。

## 4. 指标口径

### 房间

沿用 `flywheel_service.summarize_room/aggregate`，新增：

| 字段 | 含义 |
| --- | --- |
| `llm_calls` | 本局 LLM 调用次数 |
| `prompt_tokens` / `completion_tokens` / `total_tokens` | token 用量 |
| `llm_latency_ms_total` | LLM 调用总耗时 |
| `llm_latency_ms_avg` | 单次 LLM 平均耗时 |
| `avg_action_latency_ms` | 玩家行动平均耗时 |
| `extra_turns` | 固定动作耗尽后的自适应续接回合数 |

### 角色 Agent

| 字段 | 含义 |
| --- | --- |
| `model_rate` | `source=model` 占比 |
| `signature_2_3_rate` | 服务端补足后 2–3 项签名技能占比 |
| `name_valid_rate` | 常见外国全名（含 `·`）占比 |
| `occupation_match_rate` | 职业包含用例期望词的比例 |
| `avg_latency_ms` / `total_tokens` / `estimated_cost_usd` | 延迟与成本 |
| `failures` | source/职业/技能/姓名的逐条失败 |

## 5. 真实模型的回放口径

Mock 飞轮要求重复局签名一致；真实模型受采样影响，签名天然不一致。
因此：

- `--real` 时基线比较传 `require_replay=False`，不把跨局签名差异当回归；
- 报表仍保留 `replay_consistent` 字段，供人工查看；
- 真实基线建议 `--repeats 3`，用完成率/召回均值而不是单局值。

## 6. 角色 Agent 模型选择

v4 推理模型下实测：

| 模型 | 平均延迟 | 质量 | 结论 |
| --- | --- | --- | --- |
| `deepseek-v4-pro` | 20–60s/次，连续请求偶发降级 | 职业匹配好 | 质量优先，交互等待长 |
| `deepseek-flash` | 6.9s/次（6 条用例） | 6/6 通过、职业 100% | 交互默认 |

因此新增 `CHARACTER_AGENT_MODEL`：

- 空值回退 `DEEPSEEK_MODEL`；
- 本地默认 `deepseek-flash`，主 GM 仍是 `deepseek-v4-pro`；
- 角色 prompt 增加“用户明确给出职业时必须直接使用”；
- 服务端 `_fill_basic_fields` 增加摄影/潜水/水手等关键词兜底，
  即使模型回落到“调查员”也会按用户原话纠正。

## 7. 实测结果

`data/golden/flywheel/coc_v4_pro_baseline.json`：

| 维度 | 指标 | 值 |
| --- | --- | --- |
| 房间 | 完成率 / 结局率 / 锚点 | 100% / 100% / 100% |
| 房间 | 必需事实召回 | 0.863 |
| 房间 | 工具失败 / 错误 / 降级 / 泄露 | 0 / 0 / 0 / 0 |
| 房间 | LLM 调用 / tokens | 39 次 / 191,550 |
| 房间 | LLM 单次平均 / 行动平均 | 12.2s / 24.3s |
| 角色 | 通过率 | 6/6 |
| 角色 | model / 2–3 技能 / 姓名 / 职业 | 100% / 100% / 100% / 100% |
| 角色 | 平均延迟 / tokens / 成本 | 7.8s / 11,655 / $0.009 |

配置：房间 `deepseek-v4-pro` + effort low；角色 `deepseek-flash`。

## 8. 分阶段 effort

GM 两阶段已支持独立覆盖：

```dotenv
LLM_REASONING_EFFORT=low
LLM_PLAN_REASONING_EFFORT=low      # 工具规划求快
LLM_NARRATE_REASONING_EFFORT=high  # 叙事求质
```

`reasoning_effort_param(phase)` 的优先级：阶段配置 > 全局配置 >
服务端默认；非法值回退全局。辅助 Agent（角色、故事、道具、审核、暗线）
仍使用全局 effort。

## 9. 缺口

- 主循环仍是固定 6 条动作；自适应只发生在动作耗尽后的收尾阶段；
- 辅助 Agent 尚未按任务分阶段配置 effort；
- 真实基线为房间 3 局 + 角色 1 轮，跨模型升级需重新生成；
- 角色用例的职业兜底是关键词表，新职业需补模板或关键词。
