# 角色 Agent Trace（2026-12-07）

## 目标

能回答：

- 模型原始返回了什么；
- 合并后角色卡是什么；
- 哪些字段是 fallback 补的；
- 哪些技能是服务端自动分配的；
- 真实模型失败时是否回退到 mock。

## 数据

新增 `character_agent_trace` 表：

- `profile_id` / `room_id` / `character_id`
- `provider` / `model`
- `source`：`model` / `mock` / `fallback_to_mock`
- `request_json`：消息与 draft
- `raw_output_json`：模型解析后的 JSON
- `sheet_json`：最终角色卡
- `fallback_fields_json`：由服务端补全的字段
- `server_skills_json`：服务端提升的技能
- `ready`

迁移：`0023_character_agent_trace`。

## 记录时机

`CharacterAgentService.chat` 每次调用后写入：

- 真实模型成功：`source=model`，`raw_output` 为解析后 JSON；
- mock：`source=mock`；
- 真实模型异常后回退：`source=fallback_to_mock`，附错误摘要。

记录失败不影响对话返回。

## 查看

API：

```text
GET /api/v1/me/character-agent-traces?profile_id=1&limit=5
```

CLI：

```bash
.venv/bin/python scripts/character_agent_trace.py list --profile 1 --limit 5
```

## fallback 字段判定

当前按“原本为空、模型 raw output 没有提供、最终非空”判定：

- `name`
- `gender`
- `occupation`
- `age`
- `background.personal_description`
- `background.ideology`
- `secret_line`

这不是逐字段来源追踪的最终形态，但足以回答“这次是否套用了兜底模板”。

## 未做

- 精确标注每个字段来自模型/模板/服务端；
- token 与延迟成本聚合；
- trace 保留周期与清理策略；
- 角色生成质量飞轮指标。
