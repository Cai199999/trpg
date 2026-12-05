# 2026-12-05 CoC Agent 推进评测

## 目标

对当前 CoC Agent 的“推进”做一次可复现评测：

- 是否完局；
- 每回合是推进节点、获得线索/NPC 信任、检定代价，还是空转；
- 卡关引导、重规划、自动结算、降级是否异常；
- 把评测口径固化成脚本，后续 Agent 改动可重复跑。

## 评测入口

```bash
python scripts/eval_progress.py --db data/e2e/modes_xxx.db --ruleset coc7e
python scripts/eval_progress.py --db a.db --db b.db --ruleset coc7e --json
```

口径：

- 结构性推进：`node` / `ending`；
- 有收获：`clue` / `npc` / `check` / `cost`（失败但有代价也算有效回合）；
- 空转：`flavor`；
- `fallback` / `repeat` 单独统计。

## 评测样本

真实 DeepSeek，CoC 1 局 6 行动，AI GM，`--repeats 3`：

- 数据库：`data/e2e/modes_20261205_202745.db`
- 报告：`data/e2e/modes_20261205_202745.md`

## 结果

| 指标 | 结果 |
| --- | --- |
| 完局率 | **3/3（100%）** |
| 行动回合 | 18 |
| node / ending | 12 / 3 |
| clue / npc / check / cost | 0 / 0 / 0 / 3 |
| 空转（flavor） | **0** |
| fallback / repeat | 0 / 0 |
| 工具失败 | 0 |
| 自动结算 | 0（5 次均为 LLM 主动结算） |
| 重规划 / recovery 节点 | 0 / 0 |
| 引导耗尽 | 0 |
| keeper 失败代价比 | 1.0（每局） |
| 诊断状态 | 3/3 ok |

节点/结局推进率 **83%**，其余 17% 是“NPC 社交检定失败但有代价”的回合，
没有纯空转。每局第 1 个行动“向旅店老板打听”都是 persuade 检定失败
（目标 30，掷出 70/38/36），NPC 拒绝透露知识；随后 4 个调查行动正常推进，
最后 1 个行动抵达结局。失败被守秘人契约记为代价，未阻断推进。

## 评测中发现并修复的问题

### 1. 诊断器读错进度字段

`TurnSnapshot` 把进度写在 `extra.progress`，但 `diagnose_snapshots`
读的是顶层 `payload.progress`，导致真实评测里 `turn_progress` 恒为空，
“无推进回合”无法区分 productive / stalled。

修复：优先读 `extra.progress`，兼容旧快照顶层字段。

### 2. 结局挂在当前节点时未标记 ending

`_turn_progress` 只有当 `node_advanced=True` 才标记 `ending`；
实际 `resolve_node` 可以在当前节点直接触发结局，`current_node` 不变，
于是最后回合被标成 `clue`，同时诊断把结局后的剩余节点误报为不可达。

修复：

- `ending_reached` 只看 `state.ending_id`，不再依赖节点变化；
- `_turn_progress` 优先返回 `ending`；
- 诊断在 `reached_ending` 后不再报 `graph.unreachable_nodes` 与
  `graph.no_reachable_ending`。

### 3. npc_talk 的嵌套检定被忽略

`npc_talk` 把检定结果放在 `result.check`，`_extract_check_state`
只读 `result.state`，导致失败的社交检定被标成“氛围互动”而不是“检定失败”。

修复：`_extract_check_state` 支持 `result.check.state/detail`。

## 结论

- 当前 CoC Agent 的推进主路径健康：3/3 完局、0 空转、0 降级、
  0 自动结算、0 引导耗尽；
- 失败前进有效：所有失败回合都有可见代价；
- 第 1 个 NPC 社交行动摩擦偏高：记者预制卡没有社交技能，
  persuade 默认目标 30，失败率高。建议后续给预制卡补一个社交技能，
  或让 Agent 根据角色卡选择 approach；
- RAG 在调查/社交回合有 3–4 次空召回，属于 info；后续应接入
  期望线索的 recall 断言，而不是只看是否为空。

## 验证

- 全量：**277 passed**
- 新增 `scripts/eval_progress.py` 与 `tests/test_eval_progress.py`；
- 诊断测试覆盖 `extra.progress`、结局后图告警抑制、嵌套检定。
