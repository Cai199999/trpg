# 上下文压缩说明与前后对比

> 日期：2026-12-04  
> 范围：主 GM Agent 的 prompt 上下文  
> 状态：本地已实现，未提交；基线提交 `0307f8b`

## 1. 为什么要压缩

真实 E2E 显示：

- 一局 6 回合约 12–15 万 tokens；
- 其中 **98.4% 是 prompt**，只有 1.6% 是模型输出；
- 每次 LLM 调用都重复注入大量“本轮用不到”的信息。

所以压缩的目标不是让模型少说话，而是**让每次调用只带本轮需要的信息**。

## 2. 压缩原则

1. **去重复**：完整 run_sheet 与 `world`、`module`、`scene` 有大量重复。
2. **按阶段裁剪**：规划阶段需要工具目录；叙事阶段不允许调工具，就不需要工具目录。
3. **Mock 专用字段不进真实 prompt**：`mock_script` 只服务 Mock 引擎。
4. **内部状态不外露**：计时、去重、提示节流等字段不参与叙事。
5. **隔离即省 token**：主 GM 不再读取暗线私聊，只拿紧凑结果，既安全又省 prompt。
6. **保留叙事必需层**：world、scene、ruleset、recent messages、retrieval、memory 不动。

## 3. 具体改了什么

### 3.1 主 GM 不再读暗线私聊

- `list_messages(..., include_player_gm=False)`：
  - 排除 `gm.message`；
  - 排除 `gm.reply`。
- 玩家自己的界面仍能看到这两类消息。
- 主 GM 只通过 `secret` 紧凑层拿到：
  - `public_safe_summary`
  - `effects`
  - `constraints`

### 3.2 run_sheet 瘦身

压缩前：把完整 `run_sheet` 注入每次调用，包括：

- key_nodes / links；
- clues；
- endings；
- npcs；
- scene；
- mock_script；
- instance。

压缩后只保留：

```json
{
  "id": "...",
  "title": "...",
  "premise": "...",
  "opening": "...",
  "instance": {...}
}
```

Mock 模式额外保留 `mock_script`；真实模型不注入。

### 3.3 mock_script 只给 Mock

- `module.mock_script` 真实模型下为 `null`。
- 生成式故事的脚本只在 Mock 模式放进瘦身后的 run_sheet。

### 3.4 叙事阶段不注入工具目录

- `phase == "plan"`：完整 `tool_catalog`。
- `phase == "narrate"`：`tool_catalog = []`。
- 叙事阶段本来就被要求“不要输出 tool_calls”，目录没有用途。

### 3.5 清理内部 state 字段

从主 GM 上下文中移除：

- `pending_hint`
- `node_attempts`
- `secret_threads`（旧兼容字段）
- `last_progress_at`
- `turns_since_progress`
- `last_hint_at`
- `party_warnings`

保留叙事需要的：

- `current_node_id`
- `resolved_nodes`
- `clues`
- `flags`
- `clock_min`
- `ending` 等。

### 3.6 终局自动推进

终局节点没有后续 links；只要本轮出现 skill/attack 检定，就允许自动结算，避免模型在最后一步只叙事不推进。

## 4. 压缩前后字段对照

| 上下文部分 | 压缩前 | 压缩后 | 原因 |
| --- | --- | --- | --- |
| `run_sheet` | 完整节点/线索/结局/场景/脚本 | id/title/premise/opening/instance | 与 world/module 重复 |
| `module.mock_script` | 总是注入 | 仅 Mock | 真实模型不用 |
| `ruleset.tool_catalog` | 所有阶段 | 仅 plan/start | 叙事阶段禁止工具 |
| `state` 内部计时 | 注入 | 移除 | 不影响叙事 |
| `messages` | 含当前玩家 GM 私聊 | 主 GM 排除 `gm.*` | 隔离 + 省 token |
| `secret` | 无 | 已解析紧凑结果 | 暗线黑箱的正确出口 |
| `world/scene/ruleset` | 保留 | 保留 | 叙事必需 |

## 5. Token 对比

### 5.1 压缩前（5 局真实模型）

| 场景 | 单局 tokens | Prompt | Completion | Prompt 占比 |
| --- | --- | --- | --- | --- |
| 自定义灯塔 | 125,128 平均 | 123,059 | 2,070 | 98.3% |
| CoC | 145,536 | 143,212 | 2,324 | 98.4% |
| DnD | 153,618 | 151,452 | 2,166 | 98.6% |

- 每局 13 次调用；
- 单次 prompt 约 **9.4k–11.7k tokens**；
- 总 prompt 占比 **98.4%**，completion **1.6%**。

### 5.2 压缩后（6 局完局样本）

| 场景 | 单局 tokens | Prompt | Completion | Prompt 占比 |
| --- | --- | --- | --- | --- |
| 自定义灯塔 | 61,123 / 59,209 / 67,972 | 58,594 / 56,872 / 65,451 | 2,529 / 2,337 / 2,521 | 95.9%–96.3% |
| CoC | 72,973 / 74,579 | 70,218 / 71,758 | 2,755 / 2,821 | 96.2% |
| DnD | 79,991 | 77,603 | 2,388 | 97.0% |

- 6 局合计：**415,847 tokens**
  - Prompt：**400,496（96.3%）**
  - Completion：**15,351（3.7%）**
- 平均每局：**69,308 tokens**
  - Prompt：66,749
  - Completion：2,559
- 每局 13 次调用：
  - 平均 prompt/次：约 **5,134**
  - 平均 completion/次：约 **197**
- 每回合（6 回合）：
  - 平均 prompt：约 **11,125**
  - 平均 completion：约 **427**

### 5.3 降幅

| 场景 | 压缩前 | 压缩后 | 降幅 |
| --- | --- | --- | --- |
| 自定义灯塔 | 125,128 | 62,768 | **-49.8%** |
| CoC | 145,536 | 73,776 | **-49.3%** |
| DnD | 153,618 | 79,991 | **-47.9%** |
| 总体平均 | 134,908 | 69,308 | **-48.6%** |

- 单次 prompt 从 **9.4k–11.7k** 降到 **4.4k–6.0k**。
- Completion 没有下降，叙事输出仍然完整；节省全部来自 prompt。

## 6. 为什么 prompt 仍占 96%

压缩掉的是“重复的 run_sheet / 工具目录 / Mock 脚本 / 内部状态”，但每轮仍然要带：

- 系统提示与规则说明；
- world（剧情、当前节点、NPC、线索）；
- scene（地图区域与 token）；
- 最近对话；
- 检索层；
- 记忆摘要与高亮；
- 角色卡与状态；
- 工具目录（仅规划阶段）。

这些是叙事连续性的基础，所以不能一次砍光。

## 7. 下一刀可以砍哪里

按收益从高到低：

1. `world.npcs`：只保留当前场景相关 NPC，knowledge/secret 截断。
2. `messages`：12 条 / 3000 字符预算，可降到 8 条 / 2200 字符。
3. `state`：只保留当前节点、线索、关键 flags。
4. `scene`：只传当前区域与相邻区域，不传完整地图。
5. 规划阶段与叙事阶段拆分上下文：叙事阶段不传工具目录（已做），还可以不传完整 NPC 知识。
6. 如果模型供应商支持 prompt caching，把稳定前缀（系统提示/规则）缓存。

## 7.1 常驻故事圣经（长局补强）

为了缓解长局细节丢失，新增轻量 `story_bible`：

```json
{
  "premise": "主线前提",
  "current_objective": "当前节点标题 + 标准提示",
  "resolved_beats": ["已完成的主线节点标题"],
  "remaining_beats": ["未完成的主线节点标题"],
  "key_flags": ["关键剧情标记"]
}
```

- 只放“主线骨架”，不放完整节点图、线索、结局或场景。
- 同时把记忆摘要从最近 2 条提升到 4 条，补回更早的阶段总结。
- 主 GM 提示明确：`remaining_beats` 只是内部骨架，不能提前说给玩家。

Token 影响：

| 场景 | 无故事圣经 | 有故事圣经 | 增量 |
| --- | --- | --- | --- |
| 自定义灯塔 | 61–68k | 64,036 | +约 1.1k |
| CoC | 73–75k | 73,860 | +约 0.1k |
| DnD | 80k | 81,326 | +约 1.3k |

故事圣经本身约增加 **1–3%** 的 prompt，但显著降低长局“忘记已发生节点/伏笔”的风险。

## 7.2 检索与输出稳定性（低风险增强）

- **BM25 混合检索**
  - 在原有中文 bigram 关键词分之上叠加轻量 BM25（k1=1.5, b=0.75）；
  - 不引入向量库、不增加 prompt 长度；
  - 对重复词、长文档和“门后/日志”这类关键词命中更稳。
- **LLM JSON 重试**
  - 只有 JSON 解析失败时才追加一次“请只输出合法 JSON”的修复请求；
  - 合并两次调用的 token usage；
  - 网络/额度错误仍直接降级，不放大故障；
  - 正常路径没有额外调用，不影响用户体验。
- 验证：
  - `pytest -q`：**166 passed**；
  - Mock E2E：**3/3 完局**。

## 8. E2E 结果

- Mock E2E：3/3 完局。
- 真实模型压测：**7 局 6 完局**。
  - 自定义：3/3。
  - CoC：2/3；失败局是模型在终局发起 `ask_player` 后脚本行动耗尽，重跑 2/2。
  - DnD：1/1。
- 0 泄露、0 fallback、0 工具失败。
- 加故事圣经后重跑三场景：**3/3 完局**
  - 自定义 64,036
  - CoC 73,860
  - DnD 81,326
- `pytest -q`：163 passed。

## 9. 结论

这次压缩把单局真实 token 从约 **13.5 万**降到约 **6.9 万**，降幅 **48.6%**，且没有降低叙事输出质量。

剩余成本仍然是 prompt 占比过高；下一阶段应继续做“按场景/按阶段裁剪”，而不是砍输出。
