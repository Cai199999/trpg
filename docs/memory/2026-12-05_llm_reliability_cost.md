# 2026-12-05 LLM 传输重试、优雅降级与成本估算

## 背景

两局真机实测（room 3/4）暴露出两个问题：

- room 4 在 16:17 两次遇到 DeepSeek 402，旧逻辑把“额度不足”直接写进
  `narrative.completed`，玩家看到红色系统文案占据 GM 叙事位；
- 失败回合仍会 `clock_min += 1`、写入 `node_attempts`，同一行动在恢复后
  可能被当成“重复行动”，复述失败回合而不是重新生成；
- 单局约 8.2 万 prompt token，但 analytics/diagnosis 只报 token，
  没有估算成本，无法判断公开内测的预算。

## 改动

### 1. 传输层重试（`openai_compat.py`）

- 仅重试：超时、连接/读写失败、HTTP 408/425/429/5xx。
- 不重试：402 额度不足、401/403 鉴权失败、200 但内容非法 JSON
  （后者由原有一次“格式修复”重试处理）。
- 指数退避 + 抖动：`LLM_MAX_RETRIES`（默认 2）、
  `LLM_RETRY_BASE_SECONDS`（0.8）、`LLM_RETRY_MAX_SECONDS`（8.0）。
- 402 明确不重试，避免一次额度失败放大成多次请求。

### 2. 降级不再污染对局状态（`game_service.py`）

- 开局 LLM 失败：改用模组自带 `opening` 作为开场白，另发
  `system.message` 说明降级与恢复方式，不再把错误文案当 GM 台词。
- 行动叙事失败：
  - 不写 `narrative.completed`，改发玩家可见的 `system.message`；
  - 不推进 `clock_min`（失败回合不计入剧情时间）；
  - 不写 `node_attempts`（同行动可直接重试，不会被判重复）；
  - 不追加卡关提示；
  - `llm.fallback` 仍写 `error_kind` 供诊断。
- 只有“规划失败但叙事成功”的回合仍按正常叙事处理；
  只有 `narrate_error` 才走上述降级路径。

### 3. 成本估算

- 新增 `LLM_INPUT_PRICE_PER_M_TOKENS` / `LLM_OUTPUT_PRICE_PER_M_TOKENS`
  （美元/百万 token）。
- `GET /analytics` 的 `llm.estimated_cost_usd` 与
  `GET /diagnosis` 的 `metrics.llm.estimated_cost_usd` 输出估算成本；
  仅用于报表，不参与调用决策。
- 实测 room 4：约 8.2 万 prompt + 3.5k completion，
  按默认价格估算约 US$0.026/局。

## 验证

- 新增传输测试：503 重试后成功、402 只请求一次。
- 新增降级测试：叙事失败不推进时钟、不写 `node_attempts`，
  同行动重试可正常生成新叙事。
- 新增 cost 断言：mock 局成本为 0；诊断聚合 token 与成本。
- 全量：**262 passed**。
