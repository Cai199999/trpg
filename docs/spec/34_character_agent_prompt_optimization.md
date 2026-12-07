# 角色 Agent Prompt 优化（2026-12-07）

## 目标

降低角色 Agent 的输入 token、生成时间和成本，同时保持：

- 真实模型成功率；
- 职业匹配；
- 2–3 项签名技能；
- 姓名合法；
- 属性/背景完整。

## 改动

1. **压缩 requirements**
   - 不再把完整技能目录、职业目录、bases 注入 prompt；
   - 只保留 `minimums / maximums / points_total / skill_points` 摘要。
2. **首轮行为**
   - 直接给属性、技能、背景、姓名建议；
   - 只问 1–2 个真正缺失的关键信息；
   - 不逐项询问八项属性；
   - 无姓名时直接使用常见外国全名，不先问姓名；
   - 性别不确定留空，不追问。
3. **签名技能**
   - 自建技能最多保留 1 项；
   - 自建技能保持默认 1，不再分配标准点；
   - 标准技能补足到总数 2–3。

## 实测

5 个职业用例，真实模型：

| 指标 | 优化前 | 优化后 | 变化 |
| --- | --- | --- | --- |
| 总 token | 20,737 | **5,629** | **-72.9%** |
| 总成本 | $0.007654 | **$0.003390** | **-55.7%** |
| 平均延迟 | 3939 ms | **3637 ms** | **-7.7%** |
| 模型成功率 | 80% | **100%** | +20pp |
| 2–3 技能率 | 20% | **100%** | +80pp |
| 姓名合法率 | 60% | **100%** | +40pp |
| 职业匹配率 | 80% | **100%** | +20pp |

失败数：0。

## 基线回归

```bash
# 固化基线
.venv/bin/python scripts/character_agent_stability.py --repeats 1 \
  --write-baseline data/golden/character_agent/baseline.json

# 回归比较
.venv/bin/python scripts/character_agent_stability.py --repeats 1 \
  --baseline data/golden/character_agent/baseline.json
```

阈值：

- model_rate / signature_2_3_rate / name_valid_rate / occupation_match_rate
  下降不超过 0.05；
- 平均延迟、成本上升不超过 25%；
- 失败数不得增加。

## 说明

- 输入 token 降幅来自 requirements 去目录化与首轮指令收紧；
- 延迟下降有限，因为模型生成时间仍占主要部分；
- 后续若继续优化，应优先做流式输出或更小模型，而不是继续压 prompt。
