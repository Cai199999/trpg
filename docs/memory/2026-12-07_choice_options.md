# 2026-12-07 幻象选择结构化

## 结果

当前节点的可达方向变成结构化选项，并进入叙事 prompt 与快照。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`342 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 选项生成 | `app/domain/choice_options.py` |
| 条件 | `link_eligible`：条件/关键词/排除关键词 |
| 文本 | `bridge` → 目标标题 → link keywords |
| 暴露控制 | `public_options` 只输出 id/text，不含 target |
| Prompt | `choice_guide`：只围绕可达方向，不暴露节点 ID |
| 快照 | `choice_options`、`choice_illusion` |
| 测试 | `tests/test_choice_options.py` |

## 规则

- 目标节点必须存在，否则跳过；
- 只选 eligible links；
- 所有选项同目标时 `illusion=true`，仍可用于过渡场景；
- `distinct_targets` 表示真实分支数量；
- 选项文本不包含节点 ID、秘密或未发现路径；
- 叙事 prompt 不得发明 options 之外的可达方向。

## 验证

- 正常双分支生成两个文本选项；
- 同目标双选项标记 illusion；
- 失效条件、缺失目标被过滤；
- prompt 包含可达方向且不含节点 ID；
- 快照记录选项与 illusion；
- 全量 342 项测试通过。

## 未做

- NPC 主动介入与世界后果的独立策略路由；
- 生成式故事保底覆盖测试；
- 选项与玩家输入的自动匹配评分。
