# SAN 与神话生命周期（第一版）

> 状态：已实现。目标来自 `47_coc_experience_target.md` 的第 2 条硬性底线。

## 1. 已实现

### 短暂疯狂（Bout of Madness）

- 触发：单次理智检定损失 ≥5；
- 数据：`app/domain/coc_madness.py` 的 `BOUTS`；
- 结果：
  - `sheet.madness.temporary` 记录发作类型；
  - conditions 增加 `临时疯狂（名称）`；
  - state flags 增加 `temporary_insanity`、`bout:<id>`；
  - 事件 `sanity.bout`。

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

## 5. 仍待补

- 疯狂发作持续时间的强制结算（目前是条件 + 数据，不自动倒计时）；
- 恐惧症/躁狂的长期治疗与恢复；
- 神话法术、仪式、神话生物；
- 神话知识获取对技能/理智的完整联动；
- 官方表格的完整复刻（当前是原创数据表）。
