# DeepSeek V4 接入与运行手册

> 版本：v0.3.19  
> 更新：2026-12-08  
> 状态：已接入并完成真实模型飞轮  
> 关联：`04_roadmap_and_engineering.md`、`35_character_agent_streaming.md`

## 1. 结论

当前账号可用的 v4 模型：

| 模型 id | 名称 | 定位 | 备注 |
| --- | --- | --- | --- |
| `deepseek-v4-pro` | DeepSeek-V4-Pro | 主 GM、叙事、裁决、角色 Agent | 文本 |
| `deepseek-flash` | DeepSeek-V4.1-Flash | 故事草稿、道具、语义审核、辅助任务 | 文本 + 图片 |
| `deepseek-chat` | 旧别名 | 兼容旧配置 | 实测会被路由到 flash |

两个 v4 模型都是**推理模型**：响应包含 `reasoning_content`（思维链）与
`content`（可见正文），思维链 token 计入 `completion_tokens`。
平台只读取 `content`，思维链不落库、不透传给玩家。

## 2. 运行策略

**默认运行时统一 `deepseek-flash`（V4.1-Flash），不使用 `deepseek-v4-pro`。**

- 所有 Agent 显式配置 flash；
- flash 是推理模型：`reasoning_effort=low`，预算覆盖思维链 + 正文；
- v4-pro 只作为可选实验档：离线评测、关键单局，不默认上线。

### 2.1 默认档

```dotenv
LLM_PROVIDER=openai_compatible
DEEPSEEK_BASE_URL=https://api.deepseek.com/v1
DEEPSEEK_MODEL=deepseek-flash
CHARACTER_AGENT_MODEL=deepseek-flash
STORY_DRAFT_MODEL=deepseek-flash
ITEM_AGENT_MODEL=deepseek-flash
SEMANTIC_REVIEW_MODEL=deepseek-flash
LLM_REASONING_EFFORT=low
```

### 2.2 v4-pro 实验档（可选）

```dotenv
DEEPSEEK_MODEL=deepseek-v4-pro
CHARACTER_AGENT_MODEL=deepseek-flash
LLM_NARRATE_REASONING_EFFORT=high
```

`LLM_REASONING_EFFORT` 支持 `low / high / max`：

- `low`：交互默认，延迟与成本优先；
- `high`：主线叙事/复杂裁决质量优先；
- `max`：离线评测或关键单局使用。

flash 与 v4-pro 都支持该参数；非推理模型才需要留空。

## 3. 预算与超时

默认档（flash）就是推理模型，预算必须覆盖思维链：

- 推理 token 与正文共享 `max_tokens`；
- 旧的 1024/512 预算在 flash 下可能只输出思维链、正文为空；
- 因此默认档直接使用下列预算，v4-pro 实验时沿用。

推荐值：

```dotenv
LLM_PLAN_MAX_TOKENS=2048
LLM_NARRATE_MAX_TOKENS=4096
LLM_START_MAX_TOKENS=4096
LLM_STORY_DRAFT_MAX_TOKENS=2048
LLM_CHARACTER_MAX_TOKENS=4096
ITEM_AGENT_MAX_TOKENS=2048
LLM_SECRET_MAX_TOKENS=2048
SEMANTIC_REVIEW_MAX_TOKENS=2048

LLM_TIMEOUT_SECONDS=90
SEMANTIC_REVIEW_TIMEOUT_SECONDS=60
PORTAL_REQUEST_TIMEOUT=120
```

预算只是上限，不改变实际消耗；调高是为了让“思维链 + JSON 正文”都能装下。

## 4. 代码接入点

- `app/config.py`：新增 `llm_reasoning_effort`；
- `app/infrastructure/llm/base.py`：`reasoning_effort_param()` 统一生成
  `{"reasoning_effort": ...}`，只接受 low/high/max；
- 所有 OpenAI 兼容请求都注入该参数：
  - GM 规划/叙事（`openai_compat._request`）；
  - 角色 Agent（同步与流式）；
  - 故事草稿、道具 Agent、语义审核、暗线 Agent；
- 角色 Agent 流式解析 `reasoning_content`，只发送一次
  `status(stage=reasoning, label=模型正在推理…)`，不发送思维链正文；
- `usage.completion_tokens` 已包含推理 token，成本估算沿用原有口径。

## 5. 真实模型实测

### 5.1 单次调用

| 场景 | 首内容延迟 | 说明 |
| --- | --- | --- |
| v4-pro + low，短 JSON | ~1.8s | 思维链约 0.9s 后开始正文 |
| v4-pro + high，短 JSON | ~2.0s | 思维链更长，正文稍晚 |
| flash + low，短 JSON | ~1.5s | 波动较大，冷启动可能 >9s |

### 5.2 CoC 黄金集飞轮

命令：

```bash
python scripts/flywheel_baseline.py --scenario coc --repeats 1 \
  --real --model deepseek-v4-pro --effort low \
  --out data/golden/flywheel/coc_v4_pro_baseline.json
```

稳定复现结果（连续三次干净跑）：

| 指标 | 值 |
| --- | --- |
| 完成率 / 结局率 | 100% / 100% |
| 锚点命中率 | 100% |
| 必需事实召回率 | 0.857 |
| 工具失败 | 0 |
| LLM 错误 / 降级 | 0 / 0 |
| 泄露 | 0 |
| 回放一致 | True（单局） |
| LLM 调用 | 13 次/局 |
| Total tokens | 约 6.0–7.2 万/局 |
| LLM 平均延迟 | 约 8–13 s/次 |
| 玩家行动平均延迟 | 约 16–25 s/次 |

`--real` 不强制 Mock，读取 `.env` 的 provider/key；`--model` 与
`--effort` 可覆盖。飞轮报表新增 `llm_calls / prompt_tokens /
completion_tokens / total_tokens / llm_latency / action_latency`，
质量与成本在同一张表里。

### 5.3 402 降级观察

一次运行中途遇到上游 `402 Payment Required`：

- 6 次 LLM 错误、3 次降级到 Mock；
- 对局未崩溃，但完成率降为 0%、工具失败 4；
- 事件记录 `llm.fallback`，`error_kind=quota`；
- 余额恢复后重跑即 100%。

结论：402 是账号/上游状态，不是协议错误；平台的降级链路正常，
但真实模型评测必须检查 `llm_fallbacks=0` 才可作为质量基线。

## 6. 真实模型暴露的四个规则缺口（已修）

1. **自由文本 intent**
   - v4 会把玩家行动原句填进 `coc_check.intent`；
   - 旧逻辑直接判“未知检定意图”，导致工具失败；
   - 现在先按关键词回退到合法意图；只有 id 形态的未知值
     （如 `mystery_intent`）才拒绝；
   - 工具 schema 的 `intent` 增加枚举，紧凑目录也会显示可选值。
2. **属性大小写**
   - v4 常写 `DEX`/`STR`，引擎键是小写；
   - 旧逻辑判“未知属性”，且即使放过也会按默认 50 计算；
   - 现在校验与掷骰前统一 `normalize_check_args()` 归一。
3. **职业回落到调查员**
   - 模型偶发把“摄影师”等无模板职业写成“调查员”；
   - 服务端 `_fill_basic_fields` 增加摄影/潜水/水手等关键词兜底，
     用户原话优先于模型的默认职业；
   - 复测 6 条角色用例：职业匹配 100%，平均 6.9s（flash）。
4. **只给 intent 不给 skill**
   - 模型会发 `{"kind":"skill","intent":"climb"}`，旧逻辑判缺少目标；
   - `prepare_check_args()` 在意图唯一对应一个技能时补齐 `skill`；
   - 多技能意图仍要求模型明确指定，不替它猜。

## 7. 验证清单

1. `GET /api/v1/agents`：确认各 Agent 显示的 model 与预期一致；
2. 角色 Agent 流式：先收到 `status(thinking)`，推理阶段收到
   `status(reasoning)`，随后 `delta` 只包含正文；
3. `GET /api/v1/me/character-agent-traces`：确认 `total_tokens`
   包含推理 token，`source=model`；
4. 真实飞轮：`llm_fallbacks=0`、`tool_failures=0` 才视为干净基线；
5. 成本：按 v4 实际价格覆盖
   `LLM_INPUT_PRICE_PER_M_TOKENS` / `LLM_OUTPUT_PRICE_PER_M_TOKENS`，
   否则 trace 成本仍是旧价格表估算。

## 8. 缺口与后续

- 努力级别目前是全局配置，尚未按 Agent/阶段分别设置；
- 真实模型基线 `repeats=1`，跨局回放一致只用于单局内检查；
- v4 价格表未内置，成本仅作相对比较；
- 未使用 1M 上下文与图片输入能力，留给后续检索/场景切片。
