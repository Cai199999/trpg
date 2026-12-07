# 2026-12-07 飞轮基线

## 结果

第 1 批飞轮基线落地：独立评测库跑 CoC Mock 对局，输出固定指标，
并与已保存基线做回归比较。

- 基线文件：`data/golden/flywheel/coc_baseline.json`
- 脚本：`scripts/flywheel_baseline.py`
- 指标汇总：`app/application/flywheel_service.py`
- 测试：`tests/test_flywheel.py`

## 指标口径

| 指标 | 含义 |
| --- | --- |
| 无事件效果 | `effect.applied` 没有对应 `state.changed` |
| 回放一致 | 重复局的状态投影 + 关键事件序列一致 |
| 锚点命中率 | 已解决关键节点 / 当前主路径关键节点数（互斥分支不扣分） |
| 必需事实召回率 | 回合快照 `required_fact_recall` 均值；证据含消息、RAG、节点提示、已发现线索，按二元组相似度判定 |
| 矛盾检出 | 数值/状态/时间/语义 issue 总数 |
| 叙事拦截 | `narration_validation.blocked` 次数 |
| 引导分布 | `guide_attempt_count` 0/1/2/3+ |
| 引导耗尽 | 达到 3 次或 `guide.exhausted` 的回合 |
| 重规划 | `replan_triggered` 回合 |
| 工具失败 | 快照 `tool_calls.ok=false` |
| 泄露 | secret / secret_line / node / ending / dm |
| 完成率/结局率 | 是否结束并进入结局 |

## 比较阈值

默认：

- 泄露、错误、check 缺 state、无事件效果必须为 0；
- 回放必须一致；
- 完成率、召回率、锚点命中率下降不超过 0.05；
- 矛盾检出增加不超过 1；
- 工具失败不增加。

## 当前 CoC Mock 基线

- 完成率：100%
- 结局率：100%
- 锚点命中率：100%
- 必需事实召回率：0.857
- 矛盾检出：0
- 叙事拦截：0
- 引导耗尽：0
- 重规划：0
- 工具失败：0
- 无事件效果：0
- 回放一致：True
- 泄露：0

## 命令

```bash
# 固化基线
.venv/bin/python scripts/flywheel_baseline.py --scenario coc --repeats 2 \
  --out data/golden/flywheel/coc_baseline.json

# 回归比较
.venv/bin/python scripts/flywheel_baseline.py --scenario coc --repeats 2 \
  --baseline data/golden/flywheel/coc_baseline.json
```

回归时返回非 0 退出码。

## 已知缺口

- 当前基线是 Mock LLM，不是真实模型分布；
- 锚点已改为“当前主路径覆盖率”，避免把互斥分支算成漏做；
- 必需事实召回率从 0.571 提升到 0.857：证据范围扩展到节点提示与已发现线索，
  并支持二元组相似度；剩余 1 条是尚未进入的后续节点事实；
- 只做 CoC 基线，DnD/自定义尚未固化；
- 账本重放（实时状态 == 重放状态）仍未实现，当前用重复局签名替代。
