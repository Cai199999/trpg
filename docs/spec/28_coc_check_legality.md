# CoC 检定合法性：意图 → 技能 → 属性（2026-12-07）

## 目标

避免“用力量过神秘”这类不合理检定：

- 玩家只能描述行动；
- LLM/planner 只能提议检定参数；
- 引擎按规则映射校验技能与属性；
- 不合法请求直接拒绝，不掷骰。

## 规则映射

当前内置映射（`app/domain/coc_intents.py`）：

| intent | 技能候选 | 允许属性 | 关键词 |
| --- | --- | --- | --- |
| `decipher_occult` | occult / library_use | int / edu | 符文、解读、仪式、咒文、铭文、神秘、古书、刻字 |
| `investigate_scene` | spot_hidden / listen / track | int / dex | 调查、观察、搜查、查看、痕迹、抓痕、线索 |
| `climb` | climb | str / dex | 攀、爬、翻越、爬上 |
| `stealth` | stealth | dex | 潜行、躲藏、悄悄、潜入 |
| `social` | persuade / fast_talk / charm / intimidate | app | 说服、交涉、谈判、恐吓、打听、询问 |
| `fight` | fighting_brawl | str / dex | 攻击、格斗、搏斗、拳、打 |
| `first_aid` | first_aid / medicine | int / dex | 急救、治疗、包扎、伤口 |

## 校验规则

1. `coc_check` / `coc_opposed` / `coc_attack` 进入 `ToolRegistry._handle_check`；
2. CoC 规则集调用 `validate_coc_check`；
3. 已删除技能直接拒绝；
4. 未登记技能直接拒绝，不再回退 30/1；
5. 属性检定：
   - 有 `intent` 时按映射校验；
   - 无 `intent` 时从玩家行动文本推断；
   - 推断失败则保留现有行为；
6. 技能检定：
   - 有 `intent` 时校验技能是否在候选列表；
   - 无 `intent` 时只校验技能是否存在/未删除；
7. 自建技能（`skill_labels`/`skills`）允许；
8. 不合法请求返回工具错误，不生成 `check.resolved`。

## 示例

玩家：`我用力量去解读这个符文`

- 推断 intent：`decipher_occult`
- 允许属性：`int` / `edu`
- LLM 请求 `kind=characteristic, skill=str`
- 引擎拒绝：`「解读神秘文本/符文」只能使用属性：int、edu`

## 边界

- 映射目前在代码中，尚未迁入内容包 schema；
- 无独立 GM 批准层，planner 仍可主动传 `intent`；
- 未带 `intent` 的技能检定只做存在性校验；
- 语义推断是关键词兜底，不是完整 NLP；
- 自定义技能没有属性映射，默认允许。

## 测试

`tests/test_coc_intents.py`：

- 力量解读符文被拒绝；
- int 解读符文通过；
- 显式 intent + 错误技能/属性被拒绝；
- 未知技能、已删除技能被拒绝；
- 自建技能允许；
- 引擎工具入口真实拒绝/放行。
