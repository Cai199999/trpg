# 角色 Agent 稳定性采样（2026-12-07）

## 目标

用固定用例重复调用真实模型，验证：

- 是否真实模型成功；
- 职业是否符合描述；
- 是否稳定只提升 2–3 项技能；
- 姓名是否为常见现代外国全名；
- fallback 字段、延迟、token、成本。

## 用例

`data/golden/character_agent/cases.json`：

- 考古学家
- 医生
- 摄影师
- 潜水员
- 无特别职业的普通人

每个用例可声明：

- `message` 或 `messages`（多轮）
- `occupation_contains`
- `min_skills` / `max_skills`

多轮用例按 `messages` 顺序逐轮调用，后一轮带上前一轮 assistant 回复。

## 运行

```bash
.venv/bin/python scripts/character_agent_stability.py --repeats 1
```

依赖：

- CoC 服务 `127.0.0.1:8901`
- 真实模型配置
- trace / metrics 已启用

## 输出

- 每个 case/repeat 的 source、职业、姓名、技能、fallback 字段、延迟、token、成本；
- 汇总 model_rate、signature_2_3_rate、name_valid_rate、occupation_match_rate；
- 失败原因列表；
- JSON 写入 `data/eval/`。

退出码：

- 有失败或模型成功率 <0.7、签名技能率 <0.7 时返回 1。

## 姓名兜底

模型返回 `待定/未定/未知/无名/TBD` 时视为未提供姓名，
由服务端选择常见现代外国全名。

## 与飞轮统一（2026-12-08）

采样循环已抽到 `app/application/character_agent_eval.sample_cases`：

- HTTP 版：`scripts/character_agent_stability.py`；
- 进程内版：`scripts/flywheel_baseline.py --character-agent`。

两条路径共用 `_sample_row / summarize_rows`，指标口径一致；
飞轮报告新增“角色 Agent 稳定性”分区，与房间质量、成本延迟同表输出。
详见 `37_unified_flywheel.md`。

## 未做

- 自动根据失败原因改 prompt；
- 跨 provider 对比。
