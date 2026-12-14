# 2026-12-14 钟楼终局显式选择与真实模型验收

## 结论

钟楼终局不再靠“关键词 + 一次检定成败”决定。玩家做出明确选择后，结局由选择决定；检定失败只表现为代价（理智、伤势、刻痕瑕疵），不会把“等钟声走完再落笔”翻转成“提前落笔”。四类终局均已用真实模型跑通，包括一条强制失败的检定。

- 模型：`deepseek-flash`（`LLM_PROVIDER=openai_compatible`，`DEEPSEEK_BASE_URL=https://api.deepseek.com/v1`）
- 场景：`core_coc7e / the_sleepless_castle / kn_05 钟楼里的名字`
- 数据库：验收用独立 SQLite（`data/trpg_accept_*.db`），不写业务库
- 测试：全量 `643 passed`；层检查 11 层 / 114 模块 / 未归属 0，PASS

## 本次发现并修复的问题

### 1. 同回合多工具互相覆盖状态

真实模型中，`form_conclusion` 与 `resolve_node` 常在同一回合连续执行。每个工具都从回合开始时的旧快照读状态并各自回写，导致后执行的 `resolve_node` 把刚形成的结论、旗标和线索静默抹掉，`clue_05` 还会被重复揭示。

修复：`ToolRegistry._save_scene_state` 写回后同步 `ctx.state`，同一回合的后续工具从最新状态继续。

回归测试：`tests/test_tool_state_handoff.py`（主场景 + 单独场景）。

### 2. 失败检定被强制成 `ending_lost`

旧规则里 `ending_seal` / `ending_cost` 都要求 `outcome:success`，而 `ending_lost` 是 `guaranteed` 兜底。结果只要最后一次检定失败，即使玩家选择“等钟声走完再落笔”，也会得到“钟声前降临”，并且叙事和结局文本互相矛盾。

修复：

- `resolve_node` 新增 `choice` 参数；终局节点由规划器传入，值来自 `world.current_node.ending_choices`。
- `select_ending(..., choice=...)` 优先按显式选择返回结局；条件只校验知识旗标，`outcome:*` 不参与终局资格。
- 规划器漏传 `choice` 时，`infer_ending_choice` 用行动原文推断，作为兜底。
- 没有任何匹配时，`default` 先于 `guaranteed`；失败不再无条件落入 `ending_lost`。
- 叙事提示明确：`resolve_node` 返回 `ending_choice` 时，检定失败只能写成代价，不得反转选择。

### 3. 割断钟绳没有结局

故事基线要求“割断钟绳：最后一声不响，窗口不关，反而帮了艾德蒙”，但内容包原先没有对应结局，会落入 `ending_cost`。

修复：新增 `ending_cut`（`choice=cut_rope`），summary / epilogue 按故事基线的“陷阱”含义书写。

## 线索与结论

同一局真实模型游玩中确认了终局知识的获取链路：

- `clue_08` 在 `kn_04` 第二拍、搜索录音机旁时获得；
- `clue_09` 在 `kn_05` 第二拍、查看钟腹旧刻时获得；
- `concl_william_source` 由 `clue_01`（现场）+ `clue_02`（观察）+ `clue_04`（录音）形成；
- `concl_ritual_mechanism` 由 `clue_05`（现场）+ `clue_04` / `clue_08`（文档）形成；
- `concl_bell_timing` 由 `clue_08`（文档）+ `clue_09`（铭文）形成，解锁 `knows_bell_timing`。

## 真实模型验收记录

所有终局都从同一份 `kn_05` 2/3 拍、三条结论与对应旗标已形成的状态分支，最后一次行动由真实模型规划与叙事。

| 路径 | 玩家行动 | 检定 | 结局 |
| --- | --- | --- | --- |
| 钟声后落笔 | 等到最后一声钟声走完，再补完名字，让他安息 | DEX 成功 | `ending_seal` |
| 钟声后落笔（强制失败） | 深吸一口气，等到最后一声钟声走完，试着稳稳补完最后一笔 | DEX 98 / 55 失败（`DICE_SEED=74`） | `ending_seal`（失败只扣 SAN、刻痕歪斜） |
| 钟声前落笔 | 赶在最后一声钟声响起之前刻完 | — | `ending_lost` |
| 割断钟绳 | 冲过去割断钟绳，让最后一声不要响 | — | `ending_cut` |
| 阻止落笔 | 按住威廉的手，阻止他继续落笔，并把他拉开 | — | `ending_cost` |

强制失败那局的关键输出：

- 工具结果：`coc_check dex roll=98 target=55 state=failure`
- `resolve_node` 返回：`ending_id=ending_seal`，`ending_choice=write_after_bell`
- 叙事：手抖偏出半寸、刻痕留下瑕疵、随后补平；最后一声已散尽，名字完整。没有写成“提前降临”。

## 仍在的问题

1. **旧房间的剧情图是版本快照**  
   本次修复后，已有房间仍保留建房时的 endings；验收时只对验收库刷新了 endings 快照。线上旧房间若要体验新规则，需要新开房间或显式做内容迁移。

2. **`clue_08` 出现偏早**  
   在 `kn_04` 第二拍就随着录音机旁的搜索发放，仍有可能让玩家过早拿到“钟声前落笔会降临”的答案。需要真实长跑确认节奏。

3. **盲评尚未覆盖新终局**  
   `room3` 仍是偏好基线；`ending_cut` 与新的失败表现还没有进入盲评。

4. **多玩家场景未验收**  
   本次是单角色（威廉）真实模型跑通；多人分头场景下的终局选择仍需复测。
