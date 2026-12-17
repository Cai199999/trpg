# SAN 与神话生命周期（第一版）

> 状态：已实现。目标来自 `47_coc_experience_target.md` 的第 2 条硬性底线。

## 1. 已实现

### 短暂疯狂（Bout of Madness）

- 触发：单次理智检定损失 ≥5；
- 数据：`app/domain/coc_madness.py` 的 `BOUTS`（含 `duration_min`）；
- 结果：
  - `sheet.madness.temporary` 记录发作类型，以及 `started_world_clock_min` / `expires_world_clock_min`；
  - conditions 增加 `临时疯狂（名称）`；
  - state flags 增加 `temporary_insanity`、`bout:<id>`；
  - 事件 `sanity.bout`；
- 运行时到期：
  - 世界时钟推进（后台 tick / 节点 pacing / 大失败代价）以及行动/会话读取前结算；
  - 到期移除临时疯狂条件、`madness.temporary` 与相关 flags，写入 `madness.history` 与 `sanity.bout_ended` 事件。

### 长期疯狂（Indefinite Insanity）

- 触发：单局累计理智损失达到初始 SAN 的 20%；
- 数据：`LONG_TERM`；
- 结果：
  - `sheet.madness.indefinite`；
  - conditions 增加 `长期疯狂（名称）`；
  - state flags 增加 `indefinite_insanity`；
  - 事件 `sanity.indefinite`。

### 永久疯狂

- 触发：SAN 归零；
- 结果：
  - `sheet.madness.permanent = true`；
  - conditions 增加 `永久疯狂`；
  - state flags 增加 `permanent_madness_trigger`；
  - 既有 `coc_lifecycle` 可据此裁决永久疯狂。

### 神话知识

新增工具：

```text
coc_mythos_gain(amount, source)
```

- 增加 `sheet.mythos.cthulhu_mythos`；
- 每点神话值让 SAN 上限下降 1；
- 当前 SAN 超过新上限时自动压低；
- 事件 `mythos.gained`；
- state 记录 `mythos`。

## 2. 数据表

`app/domain/coc_madness.py`：

- Bouts：失忆、逃跑、尖叫、僵直、暴力冲动、幻觉；
- Long term：反复噩梦、黑暗恐惧、水声恐惧、仪式执念、被注视感。

表是可扩展数据，不在流程里写死具体故事。

## 3. Prompt

系统提示新增：

- 理智检定按成功/失败损失结算；
- 单次损失 ≥5 触发短暂疯狂；
- 阅读禁忌文本/目睹神话存在时调用 `coc_mythos_gain`；
- 神话值会降低 SAN 上限。

## 4. 真实模型验收

真实 `deepseek-flash`：

- 玩家直视镜中倒影并要求理智检定；
- 模型调用 `coc_sanity_check`；
- 损失 5 点：SAN 43→38；
- 触发 `sanity.bout`：`僵直`；
- 角色面板状态出现 `临时疯狂（僵直）`；
- 玩家阅读禁忌日记；
- 模型调用 `coc_mythos_gain`；
- 神话值 0→2，SAN 上限 99→97。

## 5. 恢复（简化版，2026-12-17 补齐）

- 短暂疯狂：按 `duration_min` 随世界时钟自动到期（见上）。
- 长期疯狂与 SAN 恢复：`coc_psychoanalysis` 精神分析检定，每个世界日（1440 分钟）一次；成功清除长期疯狂并恢复 `1d3` SAN，永久疯狂/死亡不可恢复；事件 `sanity.therapy`。
- 说明：这是原创简化机制，不引入官方规则书表格原文。

## 6. 仍待补

- 恐惧症/躁狂单独触发检定与更细的长期护理/住院流程；
- 神话法术、仪式、神话生物；
- 神话知识获取对技能/理智的完整联动；
- 官方表格的完整复刻（当前是原创数据表）。
