# 运行时模型档：全部 deepseek-flash（2026-12-08）

## 当前决定

平台运行时**全部使用 `deepseek-flash`（V4.1-Flash）**，不使用 `deepseek-v4-pro`：

- `DEEPSEEK_MODEL=deepseek-flash`
- `CHARACTER_AGENT_MODEL=deepseek-flash`
- `STORY_DRAFT_MODEL=deepseek-flash`
- `ITEM_AGENT_MODEL=deepseek-flash`
- `SEMANTIC_REVIEW_MODEL=deepseek-flash`
- `LLM_REASONING_EFFORT=low`
- 推理预算：plan 2048 / narrate 4096 / character 4096 / 草稿·道具·暗线 2048
- 超时：LLM 90s / 语义审核 60s / Portal 120s

实测 flash（low、512 tokens）返回正常 JSON，约 1.5s，含约 64 个思维链 token。

## 为什么

- v4-pro 单次 12–60s，交互等待过长，且连续请求偶发降级；
- flash 明显更快，质量在角色/叙事采样中满足要求；
- 统一 flash 比“主模型 pro + 辅助 flash”更容易预测延迟与成本；
- v4-pro 仅保留为可选实验档，用于离线评测或关键单局。

## 仍保留的能力

- `CHARACTER_AGENT_MODEL` 可为角色 Agent 单独选模型；
- `LLM_REASONING_EFFORT` 与分阶段覆盖仍然有效；
- 飞轮可随时用 `--real --model deepseek-v4-pro` 做实验；
- v4-pro 基线仍保存在 `data/golden/flywheel/coc_v4_pro_baseline.json`。

## 历史

- 2026-12-08 早些时候曾默认 `deepseek-chat`；
- 按用户要求，现统一为 `deepseek-flash`；
- `deepseek-chat` 在当前 provider 下仍可调用，但不再是平台默认。
