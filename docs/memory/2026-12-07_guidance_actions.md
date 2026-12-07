# 2026-12-07 引导动作路由：信息 / NPC / 世界后果

## 结果

五级提示升级为可检查的引导动作，补齐 SENNA 的三级策略。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`345 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 动作映射 | `guide_policy.choose_guidance_action` |
| NPC 选择 | `pick_guidance_npc`：信任最高，同信任取第一个 |
| 后果可用性 | `consequence_available`：hardcore / failure_effects / death_risk / combat |
| 渲染 | `render_guidance_action`：info / NPC / consequence / deny |
| 事件 | `hint.offered.guide_action`、`npc_id` |
| 快照 | `extra.guide.action`、`npc_id` |
| 测试 | `tests/test_intent_and_guide.py`、`tests/test_deviation_guide.py` |

## 映射

```text
standard / story / nudge → info
spotlight               → NPC（无 NPC 时回退 info）
escalate                → consequence（无后果时回退 NPC / info）
```

- NPC 文本：`「名字」提醒你：<已有提示>`；
- 后果文本：`（世界后果）<guidance.hardcore>`；
- 不新增事实，只换叙述入口；
- 硬性拒绝仍未自动选择，保留为最后手段。

## 验证

- 动作映射与回退；
- 信任最高的 NPC 被选中；
- NPC / 后果文本渲染；
- 偏离触发首次提示 `guide_action=info`；
- 全量 345 项测试通过。

## 未做

- 硬性拒绝策略；
- 玩家明确拒绝后的独立流程；
- 生成式故事保底覆盖测试。
