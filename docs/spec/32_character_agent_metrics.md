# 角色 Agent 质量指标（2026-12-07）

## 指标

基于 `character_agent_trace` 聚合：

- `total`：trace 数
- `sources`：`model` / `mock` / `fallback_to_mock` 分布
- `fallback_rate`：至少一个 fallback 字段的对话比例
- `fallback_fields_avg`：平均 fallback 字段数
- `signature_skill_counts`：服务端提升技能数分布
- `signature_2_3_rate`：2–3 项签名技能占比
- `gender_filled_rate`：性别非空比例
- `by_occupation`：按最终职业分组的总数、fallback 率、2–3 技能占比
- `avg_latency_ms` / `total_tokens` / `estimated_cost_usd`
- `alerts`：fallback 率过高、签名技能率过低、模型成功率过低

## 入口

```text
GET /api/v1/me/character-agent-metrics?profile_id=1&limit=100
GET /api/v1/me/character-agent-metrics/all?limit=500
```

`/all` 返回每个档案的分组指标，用于跨档案汇总。

## 用途

- 判断真实模型是否频繁回退；
- 判断“2–3 项签名技能”是否稳定；
- 判断 fallback 模板是否仍在大面积补字段；
- 判断性别等新字段是否被模型填充。

## 未做

- 按职业/背景分层统计；
- 与人工评分的相关性；
- 自动回归阈值。
