# 2026-12-05 回合进度徽标与“无推进”分解

> 2026-12-05 续修：诊断器已改为读取 `extra.progress`；结局挂在当前节点、
> `current_node` 不变时也会标记 `ending`；`npc_talk` 的嵌套检定会计入
> `check_state`。评测见 `2026-12-05_coc_progress_eval.md`。

## 背景

room 4 的诊断显示 6/11 个行动回合没有推进关键节点（55%），但逐回合看：

- “数数钟声”“问问他”“看看小子”是成功/失败的调查与社交，有叙事收获；
- “数一下十三”两次是 402 降级，没有工具；
- 真正空转的只有极少数。

原诊断把“没推进节点”和“空转”混为一谈，玩家也看不到自己这回合到底
获得了什么。于是新增确定性的回合进度摘要，既做 UI 反馈，也修正诊断口径。

## 改动

### 进度摘要（后端）

`GameService._turn_progress` 把每回合压成结构化标签：

| status | label | 触发 |
| --- | --- | --- |
| `ending` | 抵达结局 | 节点推进且产生结局 |
| `node` | 剧情推进 / 剧情推进 · 线索+N | 当前节点变化 |
| `clue` | 获得线索 ×N | 新线索但没有推进节点 |
| `npc` | NPC 信任提升 | `npc_talk` 的 trust_after > trust_before |
| `check` | 检定成功 / 大成功 | 无节点/线索/信任，但检定成功 |
| `cost` | 检定失败 | 失败且无其他收获（CoC 失败前进会另记代价） |
| `flavor` | 氛围互动 | 没有检定、没有收获 |
| `fallback` | 模型未响应 | 叙事降级 |
| `repeat` | 重复行动 | 重复行动短路 |

- 写入 `narrative.completed.payload.progress` 与 `TurnSnapshot.extra.progress`；
- 降级 `system.message` 也带 `progress`；
- `MessageView` 开始向叙事消息透传 payload。

### 卡关计时

`_track_progress(..., productive=True)`：节点推进、线索、NPC 信任都会重置
`turns_since_progress` 与引导计数。成功调查不再被当成卡关。

### 前端

GM 叙事气泡底部渲染 `.message-badge`，按 status 着色：
绿色（推进/结局）、蓝色（线索）、紫色（NPC）、黄色（检定）、红色（降级）。

### 诊断

`/diagnosis` 的 `routing.no_resolution` 现在拆分：

- `productive`：有线索/信任/检定收获；
- `stalled`：纯氛围互动；
- `fallback`：模型降级；
- `unknown`：旧快照没有 progress 字段。

只有 `ratio >= 0.5` 且 `stalled >= 2` 才升级为 warning，其余为 info。
新增 `metrics.turn_progress` 统计各状态回合数。

## 验证

- 单测：进度标签优先级；行动返回的叙事消息带 progress。
- 真实页面：room 5 一次 spot_hidden 困难成功，徽标显示
  “剧情推进 · 线索+1”，浏览器无 JS 错误。
- 全量：**263 passed**。
