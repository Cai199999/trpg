# 真实角色卡样本

## Harvey Walters（CoC 7e）

- 文件：`harvey_walters_coc7e.json`
- 来源：Chaosium《Call of Cthulhu》7e 规则书中的官方示例调查员 Harvey Walters；
  关键数值与角色创建过程见 Keeper Rulebook “Introducing Harvey Walters”；
  技能最终值交叉参考公开 7e 角色表 `alteregosoftware.com/cthulhu7th/HarveyWalters.pdf`。
- 设定：1920 年代《Enigma Magazine》记者，42 岁，阿卡姆；STR 20 / CON 70 / SIZ 80 /
  DEX 55 / APP 80 / INT 85 / POW 45 / EDU 84，Luck 45，HP 15，MP 9，SAN 45。
- 背景要点：个人描述“英俊、衣着考究、略微发福”；信念是“命运/征兆”；
  叔叔西奥多让他爱上考古学；珍视叔叔留下的考古文物；性格讨女士喜欢。
- 武器：.38 左轮手枪（手枪 62%，1D10，6 发，15 码）；徒手 25%，1D3。

### 使用注意

- 这是本地评测/参考样本，不随内容包自动注册为 pregen；需要在大厅选择时，
  可在 `app/content/packs/core_coc7e/manifest.json` 的 `pregens` 中登记。
- 当前 CoC 引擎会重新计算派生值。官方卡为 MOV 6、伤害加值 0、体格 0；
  引擎的派生公式尚未实现年龄 MOV 修正，且伤害加值/体格分档与官方表存在偏差，
  导入后可能显示为 MOV 7、DB 1D6、Build 2。用于规则评测时需注意。
- 大厅 CoC 创建仍有“属性最低 40”的简化点买限制，Harvey 的 STR 20 不能直接通过
  大厅导入；该 JSON 目前作为技能/字段/预算的黄金校验样本。
- 未列出的技能按 CoC 7e 基础值填写；技能最终值以公开角色表为准。
