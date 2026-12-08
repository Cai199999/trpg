# 运行模型默认档：回到 deepseek-chat（2026-12-08）

## 决定

默认运行时**不**全链路接 v4：

- `DEEPSEEK_MODEL=deepseek-chat`
- `CHARACTER_AGENT_MODEL=`（回退主模型）
- `STORY_DRAFT_MODEL=deepseek-chat`
- `ITEM_AGENT_MODEL=` / `SEMANTIC_REVIEW_MODEL=`（回退主模型）
- `LLM_REASONING_EFFORT=`（不发送 effort）
- 预算回到 1024/512 档，超时 30s / Portal 60s

v4 仅作为显式实验档，需要时整组启用：

```dotenv
DEEPSEEK_MODEL=deepseek-v4-pro
CHARACTER_AGENT_MODEL=deepseek-flash
LLM_REASONING_EFFORT=low
LLM_PLAN_MAX_TOKENS=2048
LLM_NARRATE_MAX_TOKENS=4096
LLM_START_MAX_TOKENS=4096
LLM_CHARACTER_MAX_TOKENS=4096
LLM_STORY_DRAFT_MAX_TOKENS=2048
LLM_SECRET_MAX_TOKENS=2048
ITEM_AGENT_MAX_TOKENS=2048
LLM_TIMEOUT_SECONDS=90
```

## 为什么

- v4-pro 实测单次 12–25s，角色建卡 20–60s；
- 连续请求偶发限流/降级；
- 思维链 token 让成本与延迟都高于预期；
- 当前玩法验证阶段，交互延迟比“更强模型”更影响体验。

## 仍然保留的能力

- 所有 OpenAI 兼容请求支持 `reasoning_effort`（空值不发送）；
- 角色 Agent 可用 `CHARACTER_AGENT_MODEL` 单独选模型；
- 飞轮可随时用 `--real --model deepseek-v4-pro --effort low` 做实验；
- v4 基线仍保存在 `data/golden/flywheel/coc_v4_pro_baseline.json`。

## 口径

- `deepseek-chat` 在当前 provider 下实测为非推理、约 2s 的稳定档；
- provider 的 `/models` 只列出 v4 id，但旧 id 仍可调用；
- 未来若 v4 价格/延迟改善，按实验档整组切换，不要只改主模型。
