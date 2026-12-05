# Agent 登记表

> 单一真源：`app/application/agent_registry.py`
> 查看：`GET /api/v1/agents` 或 `python scripts/agents.py`
> 自检：`python scripts/agents.py --check`（CI/提交前；失败退出 1）
> 优化与评测参考：`AGENT_QUALITY_PLAYBOOK.md`

所有会调用 LLM、或承担明确 Agent 角色的服务都必须先在登记表登记。
新增 Agent 时先加 `AgentSpec`，再写实现与测试；未实现的能力登记为
`status=planned`，避免“口头 Agent”游离在表外。

## 当前登记（11 个）

| ID | 名称 | 类型 | 模式 | 模型 | 输出预算 | 状态 | 调试入口 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `gm.coc` | CoC 主 GM Agent | llm | coc | `deepseek-chat` | plan=1024, narrate=1024, start=1024 | active | agent-trace / snapshots / diagnosis / analytics |
| `gm.dnd` | DnD 主 GM Agent | llm | dnd | `deepseek-chat` | plan=1024, narrate=1024, start=1024 | active | 同上 |
| `gm.custom` | 自定义主 GM Agent | llm | custom | `deepseek-chat` | plan=1024, narrate=1024, start=1024 | active | 同上 |
| `character` | 角色创建 Agent | llm | coc/dnd/custom | `deepseek-chat` | character=1024 | active | response.usage / response.meta |
| `story.generator` | 故事生成 Agent | hybrid | coc/dnd/custom | `deepseek-chat` | story_draft=512 | active | room.state_json.story_brief / run_sheet_json |
| `story.prep` | 故事筹备 GM 助手 | deterministic | coc/dnd/custom | — | — | active | room events |
| `gm.assist` | GM 辅助 Agent | deterministic | coc/dnd/custom | — | — | active | agent-trace |
| `secret.thread` | 暗线私聊 Agent | llm | coc | `deepseek-chat` | secret=512 | active | response.usage / agent-trace / agent_worker |
| `diagnosis` | 回合诊断器 | deterministic | coc/dnd/custom | — | — | active | snapshots |
| `avatar.generator` | 头像生成工具 | tool | coc/dnd/custom | — | — | active | response.tool_calls |
| `ai.player` | AI 玩家行动 Agent | planned | coc/dnd/custom | — | — | planned | — |

字段说明：

- `kind`：`llm`（直接调模型）/ `hybrid`（LLM 润色 + 确定性生成）/
  `deterministic`（不耗 token）/ `tool`（Agent 工具）/ `planned`（未实现）。
- `entrypoints`：真实调用入口；`debug_endpoints`：现有可观测入口。
- `max_tokens_settings`：从 `settings` 读取，不是第二套配置。

## 小型 Agent 调试案例：故事生成 Agent

故事 Agent 的 `_draft_with_llm` 只输出 4 个短字段
（title / premise / opening / beats），但原默认 `LLM_STORY_DRAFT_MAX_TOKENS=2048`。
结果是**输出预算远大于实际需要**，会放大延迟与成本。

处理方式：

1. 用 `scripts/agent_bench.py` 测 prompt：system 66 token + user 102 token；
   输出只需要 4 个短字段。
2. 把 `LLM_STORY_DRAFT_MAX_TOKENS` 从 **2048 → 512**（-75% 输出预算）。
3. 保留确定性回退：LLM 失败时仍使用标签驱动的 draft，不影响建房。

这个案例说明：小 Agent 的第一个优化点通常不是 prompt 删字，而是
**输出预算是否匹配真实产出**。

## 同批优化（CoC 相关小 Agent）

| Agent | 优化前 | 优化后 | 变化 |
| --- | --- | --- | --- |
| 角色创建 Agent（CoC 首轮 prompt） | system 2,723 token | system 429 token（首轮总 449） | **-84%** |
| 角色创建 Agent（长会话） | 12 条历史无上限 | 6 条 × 300 字符 | 线性膨胀被截断 |
| 故事生成 Agent（draft） | max_tokens 2,048 | max_tokens 512 | **-75% 输出预算** |
| 暗线私聊 Agent（长历史） | 12 条、约 2,993 token | 6 条 × 160 字符、约 1,169 token | **-61%** |

角色 Agent 的具体做法：

- 不再整表上送 47 项标准技能和完整表单 schema；服务端本来就按职业与
  预算重算技能，模型只需给属性和自定义技能增量。
- 模型返回的 `sheet` 视为**增量**，与默认卡递归合并；缺字段不会清空默认卡。
- 返回 `usage` 与 `meta.prompt_sections`，方便后续 trace 与回归。
- 请求超时从 60s 改为统一的 `LLM_TIMEOUT_SECONDS`。

复测命令：

```bash
python scripts/agent_bench.py
# agent               system    user   total    max
# character              429    1163    1592   1024
# story.generator         66     102    168    512
# secret.thread           99    1070    1169    512
```

真实模型抽检（2026-12-05）：

- 角色 Agent（CoC 首轮，真实 DeepSeek）：
  `prompt_tokens=414, completion_tokens=274`，1.94s；返回完整角色卡
  （47 项技能、默认属性、暗线），估算 prompt 相比旧版 2,723 token **-85%**。
- 故事 draft（真实 DeepSeek，512 输出预算）：3.22s 返回标题、梗概、
  开场与 5 个节拍，输出完整。
- 暗线 Agent：私聊历史裁剪为 6×160 字符，长历史 prompt 约
  **2,993 → 1,169 token（-61%）**。
- `GET /api/v1/agents` 返回 11 个 Agent，`validation_issues=[]`；
  `python scripts/agents.py --check` PASS。

## 给其他小 Agent 的调试建议

1. **先登记，再调试**：没有 ID、入口、模型、预算的 Agent 无法做回归。
2. **分开测 system / user**：`agent_bench.py` 不发网络请求，先定位是
   系统提示、历史消息还是工具目录在涨。
3. **输出预算按字段定**：只输出 3–5 个短字段的 Agent，`max_tokens` 不应
   沿用 1024/2048；过大的预算会直接抬高延迟与费用。
4. **历史必须双限**：条数 + 单条字符。A2A / 私聊类 Agent 不设上限时，
   prompt 会随会话线性增长。
5. **让服务端做确定性重算**：技能、预算、节点、骰子、结局由代码补齐；
   不要让模型重复输出完整目录，也不要把模型输出直接当真源。
6. **增量合并**：模型返回 `patch`，服务端与默认值递归合并；
   缺字段不应清空状态。
7. **确定性回退**：小 Agent 失败时要有不耗 token 的兜底（固定开场/
   标签 draft/已记录你的决定），不能只显示“……”或 500。
8. **统一传输策略**：超时、重试、错误分类复用同一套策略
   （402/401 不重试；超时/429/5xx 指数退避）。
9. **可观测**：返回 `usage`，记录 `prompt_sections`；房间级 Agent 走
   `agent-trace` / `TurnSnapshot`，独立 Agent 至少返回 usage。
10. **回归阈值**：给关键 prompt 和 `max_tokens` 加断言，避免后续改动
    悄悄把预算加回去。

## 新增 Agent 的流程

1. 在 `app/application/agent_registry.py` 增加 `AgentSpec`；
2. 实现服务并暴露入口；
3. 在测试里覆盖：registry 自检、入口、降级、prompt/输出预算；
4. 运行 `python scripts/agents.py --check` 与 `python scripts/agent_bench.py`；
5. 更新本页统计表（或直接用 `python scripts/agents.py --markdown` 生成）。
