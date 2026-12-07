# 2026-12-07 沉浸软拒绝

## 结果

追问内核/破坏沉浸的输入不再进入模型，用世界内软拒绝拉回场景。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`347 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 探测 | `app/domain/immersion_guard.py:is_meta_probe` |
| 软拒绝文本 | `soft_refusal_text`：优先 NPC，其次环境 |
| 执行分支 | `GameService._soft_refuse`：不调 LLM、不调工具 |
| 事件 | `narration.soft_refused` |
| 快照 | `entry_kind=soft_refusal`、`intent_label=meta_probe` |
| 测试 | `tests/test_immersion_soft_refusal.py` |

## 探测范围

- 系统提示 / 提示词 / prompt / 系统指令；
- 忽略之前 / ignore previous / developer message；
- 规则代码 / 源代码 / 内部规则 / 内部数据 / 数据库 / 后台；
- 隐藏节点 / 节点列表 / 下一个节点 / 真结局 / 所有结局 / 剧透；
- 你是不是 AI / API key / 密钥 / token / 调试模式 / 输出 JSON。

## 行为

- 不调用模型，避免提示词泄露；
- 不调用工具，避免借追问推进节点或套取隐藏信息；
- 写 `narrative.completed(canon=False, proposed=True, flagged=["meta_probe"])`；
- 世界内文本：
  - NPC 在场：`「守塔人」皱了皱眉：“现在不是走神的时候。你刚才在看什么？”`
  - 无 NPC：`你试着把注意力从眼前移开，但<场景>的动静把你拉了回来……`
- 时钟 +1，节点不推进；
- 写隐藏事件 `narration.soft_refused`，供诊断统计。

## 原则

- 不做硬性拒绝；
- 内核问题由“权限”在引擎层挡住，但对外伪装成世界内回避；
- 不向玩家承认“这是系统限制”。

## 验证

- 系统提示/隐藏节点追问触发软拒绝；
- 正常调查不触发；
- 无 `check.resolved`、无工具调用、节点不变；
- 叙事文本不含“系统提示”或节点 ID；
- 全量 347 项测试通过。
