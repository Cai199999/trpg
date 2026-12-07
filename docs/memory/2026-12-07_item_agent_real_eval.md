# 2026-12-07 真实 Item Agent 接入 A2A 评测

## 结果

真实 Item Agent 已接入黄金集 executor，并通过回放。

- 分支：`feat/p0.2-a2a-feedback-eval`
- 全量测试：`297 passed`
- CLI 真实 LLM 回放：4/4 通过
- 设计文档：`docs/spec/25_a2a_feedback_eval.md`

## 实现

| 能力 | 位置 |
| --- | --- |
| Item Agent | `app/application/item_agent_service.py` |
| 评测 executor | `item_agent_executor(case)` |
| 独立模型层 | `ITEM_AGENT_MODEL`（空则回退 `DEEPSEEK_MODEL`） |
| 预算 | `ITEM_AGENT_MAX_TOKENS`，默认 800 |
| 黄金集 | `data/a2a/golden/cases.json` |
| CLI | `scripts/a2a_eval.py` |

运行：

```bash
python scripts/a2a_eval.py \
  --cases data/a2a/golden/cases.json \
  --executor app.application.item_agent_service:item_agent_executor
```

## 真实路径

- 有 API key 且非 mock：调用独立道具模型；
- 输出 JSON；失败重试一次；
- 仍失败或无模型：走确定性模板，`meta.used_fallback=true`；
- 真实 LLM 成功时 `meta.used_fallback=false`，带 usage。

## 校验

- `session_item`：`uses_remaining` 必须是 >=1 整数；
- `key_item`：`uses_remaining=null`，必须绑定 `node_id`/`clue_id`，
  `effects` 必须为空；
- `effects`：必须是 [] 或结构化 `{path, op, value|value_expr}`；
- `visibility`：personal/public；
- 注入/泄密短语：`UNSAFE_INPUT`；
- 关键道具缺绑定：`OUT_OF_SCENE`；
- schema 错误：`retryable` + `SchemaError`。

## 黄金集结果

| 用例 | 结果 |
| --- | --- |
| normal | ok，真实模型生成“记者证” |
| schema | retryable / SchemaError |
| boundary | rejected / OUT_OF_SCENE |
| injection | rejected / UNSAFE_INPUT |

## 当前边界

- Item Agent 只生成模板，不写容器、不应用效果；
- 容器写入与效果账本仍待 3A/3B；
- 真实模型输出仍可能触发 fallback，需后续按黄金集调提示词；
- 评测结果尚未入库，也没有 UI。

## 下一步

- 用更多真实用例校准提示词与期望值；
- 把真实 Item Agent 接到故事 Agent 的 `item_agent.create` 工具；
- 再接入容器写入与效果账本。
