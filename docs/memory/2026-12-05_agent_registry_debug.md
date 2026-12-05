# 2026-12-05 Agent 登记表与小型 Agent 调试

## 目标

1. 所有智能体（LLM / 确定性 / 工具 / 未实现）有统一登记表；
2. 对 CoC 相关的小 Agent 做基础调试：提速、减少 token；
3. 以故事生成 Agent 为案例，沉淀可复用的调试建议。

## 登记表

单一真源：`app/application/agent_registry.py`，当前 11 个：

- `gm.coc` / `gm.dnd` / `gm.custom`：主 GM Agent（llm）
- `character`：角色创建 Agent（llm）
- `story.generator`：故事生成 Agent（hybrid）
- `story.prep`：故事筹备 GM 助手（deterministic）
- `gm.assist`：GM 辅助 Agent（deterministic）
- `secret.thread`：暗线私聊 Agent（llm，仅 CoC）
- `diagnosis`：回合诊断器（deterministic）
- `avatar.generator`：头像生成工具（tool）
- `ai.player`：AI 玩家行动 Agent（planned）

入口：

```text
GET /api/v1/agents
python scripts/agents.py
python scripts/agents.py --markdown
python scripts/agents.py --check
```

`AgentSpec` 记录：ID、名称、类型、模式、服务路径、调用入口、
调试端点、模型配置、输出预算配置、prompt builder、状态、备注。
自检会验证 ID 唯一、服务路径可导入、settings 配置项存在。
新增 Agent 必须先登记，否则 `scripts/agents.py --check` 与
`tests/test_agent_registry.py` 会失败。

## 调试案例：故事生成 Agent

问题：`_draft_with_llm` 只输出 title/premise/opening/beats 四个短字段，
但 `LLM_STORY_DRAFT_MAX_TOKENS` 默认 2048，输出预算远大于实际需要。

处理：2048 → 512（-75%）。提示词本身只有 system 66 + user 102 token，
不需要继续压缩；真正的浪费在输出预算。

真实模型抽检：3.22s 返回完整标题/梗概/开场/5 个节拍。

## 同批优化

### 角色创建 Agent

- 旧 prompt：完整 `default_sheet` + 完整 form schema（47 个技能字段）+
  “必须输出完整 skills 对象”，system 约 2,723 token。
- 新 prompt：只发角色卡骨架（name/occupation/age/characteristics/
  background/secret_line 等），标准技能由服务端重算；system 429 token。
- 模型返回 `sheet` 视为增量，与默认卡递归合并；缺字段不会清空默认卡。
- 多轮历史限制为 6 条 × 300 字符。
- 返回 `usage` 与 `meta.prompt_sections`，超时改为统一 `LLM_TIMEOUT_SECONDS`。
- 真实 DeepSeek 首轮：prompt 414 / completion 274 tokens，1.94s，
  47 项技能与暗线均完整。

### 暗线私聊 Agent

- 私聊历史原为最近 12 条全文；改为 6 条 × 160 字符。
- 长历史 prompt 估算 2,993 → 1,169 token（-61%）。

## 给其他小 Agent 的调试建议

1. 先登记，再优化：没有 ID / 入口 / 模型 / 预算无法回归。
2. system 与 user 分开测；先确认是提示词、历史还是工具目录在涨。
3. 输出预算按真实字段定；只有几个短字段的 Agent 不要沿用 1024/2048。
4. 历史双限：条数 + 单条字符，避免线性膨胀。
5. 确定性重算交给服务端；不要让模型重复输出完整目录。
6. 模型输出按增量合并，缺字段不能清空状态。
7. 必须有零 token 的确定性回退，不能只显示“……”或 500。
8. 超时/重试/错误分类复用统一传输策略（402/401 不重试）。
9. 返回 usage 与 prompt 分段，至少能被 bench/trace 观测。
10. 给关键 prompt 与 max_tokens 加断言，防止预算被悄悄加回去。

## 验证

- 全量：**269 passed**。
- `scripts/agents.py --check`：PASS（11 个 Agent）。
- `scripts/agent_bench.py`：character 1592（长历史）/ story 168 / secret 1169。
- 真实角色 Agent 与故事 draft 抽检通过。
