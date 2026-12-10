# 世界回应探针

用于 A3：检查玩家做出偏离关键节点的行动后，世界是否在 NPC、环境、时间
或道具层面产生后果。

## 当前样本

| 文件 | 模型 | 行动数 | 有世界事件 | 有意义后果 | 备注 |
| --- | --- | ---: | ---: | ---: | --- |
| `2026-12-10_castle_real.json` | deepseek-flash | 10 | 4 (40%) | 3 (30%) | 黑鸦堡雨夜，真实模型 |

## 重要发现

确定性指标只统计事件：

- `npc.talk` / `npc.event`；
- `map.token_moved` / `item.*`；
- 时间推进（`clock_min` / `world_clock_min`）；
- 其他世界事件。

真实模型的对局里，很多叙事**写出了世界后果**，但没有落成事件。例如：

- 窗外出现提灯的人；
- 走廊窗户被打开、窗台有水痕；
- 书房登记册被撕去半页；
- 地窖排水沟里出现新的低声与凹痕。

这些说明两个问题：

1. 故事 Agent 没有把“已经发生的世界变化”通过工具写进状态；
2. A3 的确定性指标会低估世界回应，需要配合 LLM Judge 或人工逐条阅读。

因此：**不能只看 responded 比例判断氛围；必须读 GM 叙事，并检查叙事里的
后果是否落库。**

## 使用

```bash
python scripts/world_response_probe.py --mock
python scripts/world_response_probe.py --real
```

探针数据：`castle_probes.json`。新增模组时复制一份并替换 actions。
