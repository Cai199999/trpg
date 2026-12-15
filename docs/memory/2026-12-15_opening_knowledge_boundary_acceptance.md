# 2026-12-15 开局知识边界修复验收记录

## 模型与场景

- 模型：真实模型 `deepseek-flash`（`LLM_PROVIDER=openai_compatible`，未使用 mock）
- 模组：`core_coc7e / the_sleepless_castle`
- 场景：4 名真人席（威廉/艾达/卢卡斯/玛拉），开局后连续 8 轮交替行动
- 脚本：`data/_accept_boundary_run.py`（独立 SQLite `data/trpg_accept_boundary.db`）
- 关注点：形成 `concl_william_source` 之前，公开与私密叙事不得确认“威廉是源头/被附身/仪式核心”

## 改动摘要

- `app/application/keeper_policy.py`：守秘人原则新增“角色知识边界”条款，明确 `gm_truth` 是 KP 真相而非角色已知。
- `the_sleepless_castle.json`：`premise` / `opening` 补共同表面目标（先弄清湿脚印和楼上的动静）；`gm_truth` 补角色开局知识边界与 `concl_william_source` 确认门槛。
- 四张 pregen 角色卡：写明“开局不知道”的边界与继续调查的动机。
- `the_sleepless_castle_story_bible.md`：同步角色知识表。
- 测试：`tests/test_keeper_policy.py`、`tests/test_sleepless_castle.py` 增加边界与共同目标断言。

## 关键输出（真实模型）

- 开局：湿脚印、维尔太太说上一批调查者失联、楼上闷响；无任何角色点破威廉。
- 第 1 轮（艾达询问威廉状态）：威廉只说睡得断续、记忆模糊；无“源头/附身”表述。
- 第 2 轮（卢卡斯提旧案）：维尔太太回避旧事，未确认现下异象与旧案关系。
- 第 3 轮（玛拉查塔楼门锁）：私密提示只问“要不要说出见过维尔太太夜里开塔楼门”，未延伸到“威廉夜行”。
- 第 4 轮（威廉查脚印）：维尔太太透露二十年前旧主人办过招魂仪式——属于其 NPC 知识表内的信息，未指向威廉。
- 第 5 轮（艾达翻睡眠记录）：明确“昨夜威廉究竟有没有真正离床，眼下仍无从判断”。
- 第 6 轮（卢卡斯查档案箱）：私密提示只确认残页还在。
- 第 7–8 轮（玛拉巡夜、威廉问钟声）：维尔太太回避，剧情推进正常；四人始终有理由继续调查。
- 自动扫描 8 轮叙事与私密 `gm.message`：未命中“威廉是源头/被附身/仪式核心/艾德蒙占据威廉”等确认模式。

## 测试结果

- `tests/test_keeper_policy.py` + `tests/test_sleepless_castle.py`：31 passed
- 全量：662 passed

## 未覆盖项

- 本脚本只跑前 8 轮，未实际走到形成 `concl_william_source` 之后的公开讨论；该方向依赖结论注入流程，后续可在完整跑团验收中补验。
