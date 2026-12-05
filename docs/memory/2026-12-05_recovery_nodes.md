# 恢复路径节点化：recovery node（2026-12-05）

## 目标

把卡关重规划从“静默放宽一条既有边”升级为**在剧情图里物化恢复节点**：

1. 不凭空生成剧情事实，目的地仍是原本被挡住的既有节点；
2. 有确定性 id、明确代价与状态变化，可被事件/快照回放；
3. 图上能看到 `source → recovery → target`，不再只有运行时特判；
4. 单房间有上限，异常时仍能回退旧策略，避免硬卡关。

## 触发条件

仍由 `replan_eligible` 控制，只在 `resolve_node` 发现正常出口全部不可用后：

- 同一节点 `guide_attempts >= GUIDE_REPLAN_THRESHOLD`；或
- 重复失败次数与无进展轮次都达到阈值。

`choose_recovery_link` 继续负责挑选目的地，优先级不变：
条件已满足只差关键词 → 未结算目标 → 原文顺序。
恢复目的地不能是另一个 recovery 节点，避免 recovery 套 recovery。

## 物化规则

模块：`app/application/replan_service.py`。

- 节点 id：`recovery__<source_slug>__<序号>`，同一 source 依次递增。
- 节点字段：`kind=recovery`、`title=绕行：<source>`、`scene_id` 继承 source、
  唯一 `links` 指向 target、`guidance` 为确定性文案。
- `recovery` metadata：`source_node_id / target_node_id / reason /
  availability_flag / cost / turn_id`。
- `cost`：`clock_min`（默认 5）、`scars=1`、`flags=[recovery_used]`。
- source 增加一条带 `flag:recovery_open__…` 条件的临时边；
  recovery 结算时由 `consume_recovery_availability` 关闭。

因为 SQLAlchemy 不会感知 JSON 列的原地修改，registry 在**深拷贝**上物化
再整体写回 `room.run_sheet_json`（`GameRepository.update_run_sheet`）。

## 进入与离开

- 进入 recovery 的同一回合：`apply_recovery_cost` 推进时钟、累加
  `recovery_scars`、写入 `recovery_used` 与临时边标记；快照记录代价。
- 下一回合：`_node_check_relevant` 把 recovery 视为过渡节拍，
  任意行动都会通过确定性兜底结算并抵达 target；不会二次卡关。
- recovery 节点不进入“关键节点记忆”、GM 后续节点列表、故事圣经
  剩余节拍与故事 brief，避免污染主线。
- 暗线 deadline 排序把 recovery 映射到 target 的位置，避免因节点追加
  到列表末尾而误判提前越过。

## 上限与回退

- `RECOVERY_ENABLED`（默认 true）
- `RECOVERY_MAX_NODES`（默认 4）
- `RECOVERY_CLOCK_MIN`（默认 5）

关闭或达到上限时，`resolve_node` 回退旧行为：只放宽一条既有 link 继续推进。
快照 `replan_mode=relaxed_edge`，诊断新增 `guide.replan_cap_fallback`。

## 观测

- 事件：`recovery.node.created`（canon）、`replan.applied`（带 mode /
  recovery_node_id / target / cost）、`state.changed(clock_min, recovery_cost)`。
- 快照 schema v3 新增：`replan_mode`、`recovery_node_id`、`recovery_cost`；
  `routing_decision` 同步携带 `replan_mode` / `recovery_node_id`。
- 诊断指标：`replan_modes`、`recovery_nodes_created`、`relaxed_edge_replans`。
- 层信号：L7 新增 `recovery_nodes_created`（`event:recovery.node.created`）。

## 测试

`tests/test_replan_and_reachability.py`：

- 物化 id、source 临时边、上限拒绝；
- 代价结算与临时边消费；
- 真实房间：卡关 → 物化 recovery → 下一回合自动抵达 target；
- 上限为 0 时回退放宽既有边；
- 诊断输出 replan_modes / recovery 指标。

全量：**230 passed**。层自检：11 层 / 76 模块归属 / 34 项信号。

## 边界

- recovery 不新增分支、不给线索，只提供带代价的过渡；
- 代价目前固定为时间 + scar，尚未按模式扣 SAN/HP；
- 上限后的回退仍是旧的“放宽既有边”，不会无限物化；
- 语义可达性把 recovery 当作普通节点，后续可为其增加专属诊断口径。
