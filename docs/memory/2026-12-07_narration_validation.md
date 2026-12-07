# 2026-12-07 生成后硬检查

## 结果

P0.2 第二段落地：叙事生成后先做确定性断言与矛盾检查，命中硬矛盾直接拦截；
语义一致性审核作为可选第二层接入。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`368 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 断言抽取 | `app/application/narration_validator.py` |
| 数值矛盾 | 明确 HP/MP/SAN/幸运/生命值 vs `derived` |
| 状态矛盾 | 死亡、永久疯狂、物品清空 |
| 时间一致性 | “过了 N 分钟/小时/天”、天亮/第二天 vs `clock_min` |
| 语义审核 | `app/application/semantic_review_service.py`，默认 disabled |
| 拦截 | 硬矛盾替换为 `ValidationResult.fallback_text` |
| 事件 | `narration.flagged` 增加 `validation`；叙事 `flagged` 增加错误码 |
| 快照 | `TurnSnapshot.narration_validation` |
| 诊断 | `narration_validation_blocked`、`narration_validation_codes` |
| 测试 | `tests/test_narration_validation.py` |

## 口径

- 只匹配明确数字或明确终局措辞，避免开放式语义判断造成误报；
- “损失 5 点理智”“恢复 3 点 HP”等增减量不算绝对值断言；
- 硬矛盾不重试生成，直接使用安全文本，保留回合其他工具结果；
- 语义审核默认关闭，显式配置 `SEMANTIC_REVIEW_ENABLED=true` +
  `SEMANTIC_REVIEW_MODEL` + `DEEPSEEK_API_KEY` 才调用；
- 语义审核异常只记录 `status=error`，不阻塞主流程；
- 时间检查以剧本 `clock_min` 为准，不读取真实时间。

## 验证

- 数值、死亡、疯狂、物品清空、时间跳跃均能拦截；
- 一致叙事与增减量措辞不误报；
- 拦截后的叙事事件、`narration.flagged`、快照、诊断一致；
- 语义审核器显式注入时可拦截，默认配置返回 disabled；
- 全量 368 项测试通过。

## 未做

- 生成前禁用词检查；
- 时间状态栏显式输出与解析；
- 世界线维度撤销与重生成；
- 语义审核的厂商切换与预算上限。
