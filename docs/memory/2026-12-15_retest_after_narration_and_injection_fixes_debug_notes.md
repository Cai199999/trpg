# 修复后重测记录：调试附注（仅调试，玩家不可见）

> 记录日期：2026-12-15  
> 入口：Portal `http://127.0.0.1:8900`；模型：真实 `deepseek-flash`。  
> 说明：本文件包含 KP/NPC 秘密、AI 角色暗线、完整状态 JSON、时钟审计事件与修复说明，禁止向玩家展示。玩家可见记录见 `2026-12-15_retest_after_narration_and_injection_fixes_player_visible.md`。

## 基本信息（调试）

| 项目 | 黑鸦堡的雨夜 | 第十三声钟 |
| --- | --- | --- |
| 房间 ID | 54 | 55 |
| 角色 | 威廉·哈珀（预设） | 威廉·哈珀（保留角色 id=2） |
| 背景/暗线提交 | story_agent | none |
| 结局 | `ending_cut`《割断钟绳》 | `ending_escape`《离开盐沼镇》 |
| ending_outcome / check_result | success / failure（代价成功） | success / auto |
| 最终 SAN | 45（当局回退） | 45 |

## 相关暗线文本（仅调试，玩家不可见）

**威廉·哈珀（玩家角色）**
> 我是受卢卡斯邀请来查黑鸦堡异象的。进堡后我的睡眠比在家更差，夜里醒来时总觉得少了什么，却记不清；我没告诉别人。我怀疑自己的睡眠和堡里的异象有关，想查清自己睡不好的真正原因。

**艾达·莫罗（AI 同伴）**
> 威廉从小睡眠不好，偶尔梦游；这次来堡后更严重，所以我陪他来。我的研究方向是梦游，一直在私人睡眠记录里记他的睡眠，这是宝贵的研究资料，需要长期观察；不告诉他，是想看他无意识中的反应。我承认自己也有点私心。

**卢卡斯·费恩（AI 同伴）**
> 我邀请侦探，是因为堡里最近出现轻微异象，我想把怪事查清楚。我撕下过旧日记的一页，藏在档案箱底，从没对别人提起；那时我只觉得那页不该留在档案里。眼下我还没把那页纸和堡里的怪事联系起来。

**玛拉·沃斯（AI 同伴）**
> 我看见维尔太太夜里自己拿着钥匙开过塔楼的门；我没敢问。我怕丢工作，也怕被当成同谋。

**维尔太太（NPC 秘密，仅调试）**
> 她每晚用自己保管的钥匙打开塔楼的门，是因为她认出附在威廉身上的东西是她失踪的弟弟艾德蒙。她只给他下安眠药、留门，想让弟弟回来，但不知道这会夺走威廉的身体。

**老守夜人（第十三声钟 NPC 秘密，仅调试）**
> 他早已听不见钟声，因为他把耳朵献给了钟

**旅店老板（第十三声钟 NPC 秘密，仅调试）**
> 他收过守夜人的钱，替他隐瞒钟楼里的东西

## 房间 54：调试附注（仅调试，玩家不可见）

### 流程概览（含校验/状态变化）

| 回合 | 玩家行动 | 检定/结果 | 线索与内部状态变化 | 耗时 |
| --- | --- | --- | --- | --- |
| 1 | 我蹲下检查门厅地毯上的湿脚印，看看泥水的新旧和走向，确认有没有回程痕迹。 | spot_hidden 检定（regular）：掷出 60，目标 80，常规成功 | clue_01: 门厅的湿脚印从大门延伸到塔楼，没有回程。；world_clock_min 0→1（pacing_beat） | 8.5s |
| 2 | 我走到塔楼楼梯口查看台阶、扶手和墙上的水痕，并留意侧廊有没有滴落的泥水。 | — | world_clock_min 1→2（world_clock_tick） | 8.2s（重试） |
| 3 | 我走到塔楼楼梯口查看台阶、扶手和墙上的水痕，并留意侧廊有没有滴落的泥水。 | spot_hidden 检定（regular）：掷出 31，目标 80，困难成功；理智检定：掷出 59，目标 45，失败，损失 1 点理智 | san 45→44（check_effect）；world_clock_min 2→3（pacing_beat） | 8.2s（重试） |
| 4 | 我顺着侧廊的泥点下到地窖，蹲下查看泥地上的两双脚印和墙角的旧靴子。 | spot_hidden 检定（regular）：掷出 75，目标 80，常规成功 | clue_03: 地窖泥地上的靴印与威廉的鞋底完全吻合。；world_clock_min 3→4（pacing_beat） | 7.6s |
| 5 | 我转头低声问玛拉：你夜里巡楼时，有没有看到维尔太太或什么异常？ | persuade 检定（regular）：掷出 52，目标 51，失败 | world_clock_min 4→5（world_clock_tick） | 14.6s |
| 6 | 我翻查地窖深处的旧档案箱和旧册子，专门翻看夹页里关于仪式和艾德蒙的记录。 | library_use 检定（regular）：掷出 30，目标 80，困难成功 | clue_07: 地窖旧日记的夹页写着：维尔太太的弟弟艾德蒙在仪式中失踪。；world_clock_min 5→6（pacing_beat） | 9.6s |
| 7 | 我把旧日记收好，顺着木梯上到塔楼卧室，检查桌上的录音机和周围积灰。 | spot_hidden 检定（regular）：掷出 23，目标 80，困难成功 | world_clock_min 6→7（pacing_beat）；道具「地窖旧日记」 | 16.6s |
| 8 | 我按下录音机播放键，仔细听磁带里的声音说了什么，并观察威廉的反应。 | psychology 检定（regular）：掷出 87，目标 80，失败 | world_clock_min 7→8（pacing_beat） | 11.0s |
| 9 | 我稳住呼吸，把磁带倒回去重新听，努力听清那个名字和后面的话，同时检查录音机下面。 | spot_hidden 检定（regular）：掷出 42，目标 80，常规成功 | world_clock_min 8→9（world_clock_tick） | 13.8s |
| 10 | 我取走录音机底下压着的东西，并继续把磁带听完，看清楚上面写了什么。 | listen 检定（regular）：掷出 37，目标 30，失败 | world_clock_min 9→10（pacing_beat） | 16.1s |
| 11 | 我定下心仔细辨认那张纸页上的字迹，并结合已经听过的磁带内容整理线索。 | spot_hidden 检定（regular）：掷出 43，目标 80，常规成功；理智检定：掷出 46，目标 40，失败，损失 2 点理智 | clue_04: 录音带里，威廉在睡眠中用另一个声音说出“把名字还给我”。；san 40→38（check_effect）；world_clock_min 10→11（pacing_beat）；道具「塔楼录音带」 | 13.9s |
| 12 | 我冲上前割断钟绳，让最后一声钟响不起来。 | dex 检定（regular）：掷出 86，目标 55，失败；理智检定：掷出 7，目标 38，极难成功，损失 0 点理智 | world_clock_min 11→12（pacing_beat）；sanity 38→36（hook_cost）；sanity 36→34（failure_cost）；SAN 当局回退；ending=ending_cut / ending_outcome=success / check_result=failure | 7.9s |

```json
{
  "room_id": 54,
  "status": "ended",
  "ended": true,
  "ending_id": "ending_cut",
  "ending_title": "割断钟绳",
  "ending_kind": "preset",
  "ending_outcome": "success",
  "ending_check_result": "failure",
  "ending_choice": "cut_rope",
  "ending_choice_label": "割断钟绳，让最后一声不响",
  "ending": "你们割断钟绳，最后一声没有响起；名字没有被带走，艾德蒙还在钟腹里，等下一次钟声。",
  "ending_epilogue": "从此每逢无风的夜里，钟楼都会自己响一声；没有人敲它。",
  "current_node_id": "kn_05",
  "resolved_nodes": [
    "kn_01",
    "kn_03",
    "kn_04",
    "kn_05"
  ],
  "succeeded_nodes": [
    "kn_01",
    "kn_03",
    "kn_04"
  ],
  "failed_nodes": [
    "kn_05"
  ],
  "node_outcomes": {
    "kn_01": "success",
    "kn_03": "success",
    "kn_04": "success",
    "kn_05": "failure"
  },
  "clues": [
    "clue_01",
    "clue_03",
    "clue_04",
    "clue_07"
  ],
  "conclusions": [],
  "clock_min": 11,
  "world_clock_min": 12,
  "turn_count": 12,
  "character": {
    "name": "威廉·哈珀",
    "hp": 9,
    "sanity": 45
  },
  "members": [
    {
      "display_name": "威廉玩家·CoC",
      "character_name": "威廉·哈珀",
      "story_injection": "story_agent"
    },
    {
      "display_name": "艾达·莫罗",
      "character_name": "艾达·莫罗",
      "story_injection": "story_agent"
    },
    {
      "display_name": "卢卡斯·费恩",
      "character_name": "卢卡斯·费恩",
      "story_injection": "story_agent"
    },
    {
      "display_name": "玛拉·沃斯",
      "character_name": "玛拉·沃斯",
      "story_injection": "story_agent"
    }
  ]
}
```

- 历史修复：结局叙述中的脱敏占位已恢复为完整句；缺少的 `SAN 38→36 hook_cost` 日志已补齐；`ending_outcome=success` 与 `ending_check_result=failure` 已拆分；`clue_07` 来源匹配、玛拉证词边界、`clue_04` 引语统一。

- 历史时钟审计事件说明：共享 MySQL `trpg_coc.room 54` 的 `event seq=22` 仍保留旧版本写入的 `state.changed(field=world_clock_min, before=1, after=2, reason=world_clock_tick)`。该事件产生于模型额度不足（402）的无效回合；**属于历史版本事件，修复后代码不再产生**（无效回合会完整回滚，不推进 `clock_min` / `world_clock_min` / `turn_count`）。为遵守共享 MySQL 只读使用原则，未删除历史行，在此明确标注。

## 房间 55：调试附注（仅调试，玩家不可见）

### 流程概览（含校验/状态变化）

| 回合 | 玩家行动 | 检定/结果 | 线索与内部状态变化 | 耗时 |
| --- | --- | --- | --- | --- |
| 1 | 我走到钟楼木门前，仔细检查门上从里面抓出来的痕迹，听门后有没有动静。 | spot_hidden 检定（regular）：掷出 42，目标 80，常规成功 | clue_01: 钟楼木门上有一道从里面抓出来的痕迹。 | 10.8s |
| 2 | 我推门进入钟室，留意背对着我的影子，同时寻找守夜人的记录本。 | spot_hidden 检定（regular）：掷出 90，目标 80，失败 | clock_min 1→11（keeper_failure_forward） | 10.3s |
| 3 | 我靠近钟绳，查看绳末和钟锤附近，试着看清第十三声是怎么响起的。 | spot_hidden 检定（regular）：掷出 12，目标 80，极难成功 | — | 9.0s |
| 4 | 我仔细检查钟绳末端缠着的灰白头发和钟锤上的刻痕，想确认是谁留下的。 | spot_hidden 检定（regular）：掷出 29，目标 80，困难成功 | clue_03: 钟绳末端缠着一缕灰白的头发。；world_clock_min 0→1（world_clock_tick） | 9.0s |
| 5 | 我盯住摇晃的钟绳和那个影子，准备在第十三声响起前动手割断钟绳。 | fighting_brawl 检定（regular）：掷出 23，目标 40，常规成功 | — | 7.2s |
| 6 | 我探头查看钟腹内壁刻满的名字，寻找最新那个没刻完的名字和刻痕内容。 | spot_hidden 检定（regular）：掷出 72，目标 80，常规成功 | clue_04: 钟腹内壁刻着仪式的最后一步：把名字还给钟。；道具「钟腹刻名拓片」 | 11.1s |
| 7 | 我最后看了一眼钟腹里的名字，决定转身离开盐沼镇，把钟声留在身后。 | — | ending=ending_escape / ending_outcome=success / check_result=auto | 11.2s |

```json
{
  "room_id": 55,
  "status": "ended",
  "ended": true,
  "ending_id": "ending_escape",
  "ending_title": "离开盐沼镇",
  "ending_kind": "preset",
  "ending_outcome": "success",
  "ending_check_result": "auto",
  "ending_choice": "",
  "ending_choice_label": "",
  "ending": "你离开了盐沼镇，把钟声留在身后。",
  "ending_epilogue": "很多年后，你仍会在没有月亮的夜里数到十三。",
  "current_node_id": "kn_05",
  "resolved_nodes": [
    "kn_01",
    "kn_02",
    "kn_03",
    "kn_04",
    "kn_05"
  ],
  "succeeded_nodes": [
    "kn_01",
    "kn_03",
    "kn_04",
    "kn_05"
  ],
  "failed_nodes": [
    "kn_02"
  ],
  "node_outcomes": {
    "kn_01": "success",
    "kn_02": "failure",
    "kn_03": "success",
    "kn_04": "success",
    "kn_05": "auto"
  },
  "clues": [
    "clue_01",
    "clue_03",
    "clue_04"
  ],
  "conclusions": [],
  "clock_min": 17,
  "world_clock_min": 1,
  "turn_count": 7,
  "character": {
    "name": "威廉·哈珀",
    "hp": 9,
    "sanity": 45
  },
  "members": [
    {
      "display_name": "威廉玩家·CoC",
      "character_name": "威廉·哈珀",
      "story_injection": "none"
    }
  ]
}
```

- 历史修复：离开行动不再触发 `ending_bell`，改为 `ending_escape`（`ending_bell` 条件排除 `flag:cut_rope` 与离开/逃逸关键词）；离开时未涉及钟锤，`clue_05` 不再发放；`world_clock_min` 补齐为 1；`ending_outcome` 与 `check_result` 拆分。
- 说明：房间 55 的 `clock_min` 在旧运行中由 `keeper_failure_forward` 一次增加 10 分钟（1→11）；新版本会为每回合 `clock_min +1` 写入 `turn_tick` 日志，并在诊断中对时钟跳变/不连续发出告警。

- 历史时钟审计事件说明（均为历史版本事件，修复后代码不再产生；共享 MySQL 历史行保留不删除）：
  - `event seq=16` `keeper.failure_forward` 与 `seq=17` `state.changed(field=clock_min, before=1, after=11, reason=keeper_failure_forward)`：旧规则在普通失败时统一 `+10` 分钟。阶段一已改为按失败等级与场景压力分级（低压力 2 分钟 / 常规 3 分钟 / 高压力 5 分钟；大失败在基础值上 ×2），并补充叙事代价提示。
  - `event seq=31` `state.changed(field=world_clock_min, before=0, after=1, reason=world_clock_tick)`：旧版本世界时钟初始化/回退问题。修复后初始化归零、写入时与数据库最新值取最大、行动租约期间后台 worker 不推进，并写入 `turn_tick` 审计日志，保证单调连续且不为 null。

## 阶段一收尾变更（后续演进计划）

1. 历史时钟审计事件：保留共享 MySQL 中的历史行，并在上述调试附注中逐条标注为“历史版本事件，修复后代码不再产生”。
2. 失败前进分级：普通失败不再统一 `+10` 分钟；由 `failure_forward_clock_minutes` 按失败等级（普通失败/大失败）、场景压力（low/normal/high）与节点显式覆写（`failure_clock_min` / `critical_failure_clock_min`）计算，事件中写入 `failure_level` / `pressure_level`，叙事提示明确要求写出拖延表现与环境推进。
3. `clue_04` 来源：确认第 11 回合的“辨认纸页”来自录音机下纸页，该纸页是录音带内容的纸面转写。`the_sleepless_castle.json` 为 `clue_04` 增加 `source_keywords`（录音/磁带/录音机/纸页/字迹/转写）与 `source_note` 明确转写关系；无关行动会被来源校验拒绝并记录 `clue.source_rejected`，公开线索事件不暴露内部 `source_note`。
4. 文档物理拆分：验收记录已拆为本文件（调试附注，含秘密/暗线/时钟审计/修复说明）与 `_player_visible.md`（玩家可见记录，不含 KP 秘密与 AI 暗线）。

自动化验证（2026-12-16）：全量测试 `743 passed`；分层检查 PASS；前端 JS 语法检查通过。

## 本轮代码修复与测试（2026-12-15）

### P0
1. 结局阶段不再套用失败线索脱敏，不再产生 `……` 占位；通用脱敏不再使用省略号占位，人名使用「某人」并保留主语。
2. 模型额度不足/无效回合（规划或叙事失败）完整回滚本回合行动、工具、角色、道具、场景与事件，不推进 `clock_min`/`world_clock_min`/`turn_count`；只记录 `turn.invalid` 与系统提示。
3. 世界时钟初始化、写入时与后台最新值合并取最大、后台 worker 在行动租约期间不推进，保证单调连续且不为 null。
4. 《第十三声钟》结局：`ending_bell` 明确条件（非 `cut_rope` 且不包含离开/逃逸等词）、更具体的词匹配评分、`default` 必须满足条件、`guaranteed` 作为最后保底。

### P1
5. `clue_05` 增加行动来源关键词（钟锤/锤上/守夜人的名字等），离开行动不发放并记录 `clue.source_rejected`。
6. `clue_04` 统一为「把名字还给我」，并加入模组 `phrase_aliases` 将旧叙事中的「把名字还给钟」规范化。
7. 钩子造成的 SAN/HP 损失写入 `state.changed`（`reason=hook_cost`），补齐 38→36→34 链条。
8. `ending_outcome` 与 `ending_check_result` 拆分：显式选择/命中行动结局时即使检定失败，`ending_outcome=success`，`ending_check_result=failure`。

### P2
9. 新增回归测试覆盖个人道具归属、暗线私聊线程、多结论路径、其余结局与 `kn_02` 镜厅分支。
10. 文档拆分为「玩家可见记录」与「调试附注」。
11. 诊断器新增告警：`turn.invalid`、`clock.jump`、`clock.non_monotonic`、`clock.discontinuity`、`clock.missing`、`clue.source_mismatch`。

自动化验证：全量测试通过；分层检查 PASS；JS 语法检查通过。
