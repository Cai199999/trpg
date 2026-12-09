# 角色背景钩子（第一版）

> 目标：对应 `47_coc_experience_target.md` 第 4 条——角色有血肉，背景驱动行动。  
> 状态：第一版已实现并完成真实模型验收。

## 1. 字段

CoC 角色卡新增可选顶层字段：

- `key_connections`：关键连接，文本，每行一人或一段关系；
- `important_person`：重要之人；
- `meaningful_place`：意义深长之地；
- `precious_item`：珍贵之物。

字段可选，不强制填写；填入后作为剧情钩子。

## 2. 角色创建

- 等待区角色表单新增：
  - 关键连接；
  - 重要之人；
  - 意义深长之地；
  - 珍贵之物。
- 角色 Agent 可编辑这些字段；
- Prompt 要求：
  - 只在玩家提供或自然需要时填写；
  - 不要编造；
  - 不公开暗线。

## 3. 预设角色

《黑鸦堡的雨夜》四名预设角色已配置：

- 威廉：艾达、卢卡斯、塔楼、父亲的怀表；
- 艾达：威廉、塔楼、睡眠记录本；
- 卢卡斯：威廉、档案室、被撕下的日记页；
- 玛拉：维尔太太、塔楼走廊、值夜钥匙。

## 4. 生成式故事

- `StoryGeneratorService.generate` 读取角色钩子；
- 写入 premise：
  `角色剧情钩子：重要之人：…；意义深长之地：…；珍贵之物：…；关键连接：…`；
- 最终正式故事生成时会带上角色钩子；
- 不绑定具体人名，换角色即换钩子。

## 5. 故事 Agent

系统提示新增：

> 关键连接、重要之人、意义深长之地、珍贵之物是剧情钩子；  
> 在合适时机让它们被卷入、被挑战或成为代价；  
> 不要一次性倾倒，也不要替玩家决定如何面对。

## 6. 验证

- 角色表单包含四个字段；
- 预设四名角色都有钩子；
- 生成式最终故事 premise 包含：
  - 重要之人；
  - 意义深长之地；
  - 珍贵之物；
  - 关键连接；
- 真实模型预设开局正常。

## 7. 仍待补

- 剧情中主动触发“重要之人被卷入”的事件模板；
- 钩子对 NPC 信任、线索解读、结局条件的正式联动；
- 角色 Agent 对钩子的追问与校验；
- 前端在角色详情中单独展示钩子。


## 8. 第二版实现记录（2026-12-09）

### 已实现

- 生成式故事 draft 阶段也带角色钩子；
- 节点 `hook_events` 数据：
  - `node_id`；
  - `field`（important_person / meaningful_place / precious_item / key_connections）；
  - `text`（支持 `{value}`）；
  - `flags`；
  - `clue_id` 可选；
- 节点结算或多拍推进时触发：
  - 写入 `state.hook_events_fired`；
  - 写入 flags `hook:<field>`；
  - 可选追加线索；
  - 发布 `character.hook` DM 事件，供故事 Agent 使用；
- 预设新增 4 个钩子事件：
  - 录音叫出重要之人的名字；
  - 怀表/珍贵之物留下痕迹；
  - 钟楼与意义之地重合；
  - 名字与关键连接重合。
- 生成式故事新增 3 个通用钩子事件：
  - 重要之人；
  - 珍贵之物；
  - 意义之地。
- 角色面板新增“背景钩子”分区。

### 真实验收

- 角色面板出现“背景钩子”；
- 威廉的重要之人“艾达·莫罗”在录音叙事中被自然点名；
- `hook_events_fired` 记录：
  - `hook_ada_recording`
  - `hook_watch`
- `character.hook` 事件只进 DM 频道，玩家只看到叙事后果。

### 仍待补

- 钩子事件目前只写 flags 与叙事，不直接改 HP/SAN；
- 尚未按钩子字段生成不同结局条件；
- NPC 信任尚未与钩子联动；
- 钩子事件文本仍是通用模板，未来可由内容包覆盖。

## 9. 第三版实现记录（2026-12-09）

### 已实现

- `hook_events` 新增可选后果字段：
  - `san_loss`：整数或骰子表达式，如 `"1"`、`"1d2"`；
  - `hp_loss`：整数或骰子表达式；
  - `npc_id` + `npc_trust_delta`：钩子触发时改变该 NPC 的信任；
  - `condition`：钩子自身的触发条件，复用 `condition_matches`（flag/clue/conclusion 等）。
- 理智损失复用 `_apply_sanity_consequences`：
  - 单次 ≥5 仍触发短暂疯狂；
  - 累计达到初始 SAN 20% 仍触发长期疯狂；
  - 钩子不另造一套理智规则。
- 预期之外的配置错误（非法骰子表达式）只写 DM 事件，不阻断节点推进。
- 预设《黑鸦堡的雨夜》：
  - 录音钩子、怀表钩子各损失 1 点 SAN；
  - 钟楼地点钩子损失 `1d2` SAN；
  - 认出关键连接时，维尔太太信任 +1；
  - 新增 `ending_bond`：钩子角色被卷入后，先救人的行动可以进入专属结局。
- 生成式故事：
  - 重要之人钩子带 1 点 SAN 损失；
  - 重要之人钩子让知情者信任 +1；
  - 新增 `ending_bond`，由 `flag:hook_person_endangered` 解锁。

### 设计约束

- 后果写在内容包/生成数据里，不在流程里写死“哪个钩子扣多少”；
- 钩子后果与检定效果共用同一角色卡字段和疯狂判定；
- 钩子仍是叙事素材：`character.hook` 事件只进 DM 频道。

### 真实验收

- 真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：
  - SAN 45 → 43：录音钩子 -1、怀表钩子 -1；
  - 钟楼地点钩子再 -1（`1d2` 掷出 1），SAN 43 → 42 区间后继续被其他理智事件消耗；
  - 四个钩子全部触发：`hook_ada_recording`、`hook_watch`、`hook_place`、`hook_bonds`；
  - `hook_bonds` 让维尔太太信任从 1 → 2；
  - 四条 `character.hook` 事件的 channel / visibility 均为 `dm`。

### 仍待补

- 钩子后果还没有“延迟发作”（例如几回合后才失去重要之人）；
- NPC 信任尚未反过来影响钩子文本或结局；
- `ending_bond` 目前只按 flag 解锁，还没有检查玩家是否真的执行了救援行动；
- 钩子与 NPC 关系的长期状态机仍未建立。

## 10. 第四版实现记录（2026-12-09）

### 已实现

- `condition_matches` 新增 NPC 信任条件：
  - `trust:<npc_id>>=2`
  - `trust:<npc_id>>1`
  - `trust:<npc_id><2`
  - `trust:<npc_id>`（等价于 `>=1`）
- `hook_events` 新增 `trust_text` 文本分层：
  - 每条 `{min_trust, text}`；
  - 按触发时该 NPC 的实际信任选择最高可用层；
  - 文本仍支持 `{value}`。
- 预设《黑鸦堡的雨夜》：
  - 认出关键连接时，维尔太太信任 1 → 2，钩子文本切换为“她第一次正眼看你”；
  - 信任 ≥2 且 `knows_william_source` 时，解锁 `ending_vale`。
- 生成式故事：
  - 重要之人钩子带 `trust_text`：知情者信任 ≥2 时会主动说出一个名字；
  - `ending_ally` 现在有两条路径：`flag:route_ally` 或 `trust:informant>=2`。

### 设计约束

- 信任只影响“钩子呈现哪一层文本”和“哪些结局可选”；
- 仍然不能绕过 `npc_talk` 的知识分层，`secret` 不会因为信任高就自动返回；
- 文本分层写在内容数据里，流程只做选择，不写死具体台词。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 玩家先与维尔太太交谈，信任到 1；
- 钟楼触发 `hook_bonds` 时信任 1 → 2；
- `character.hook` 文本实际切换为：
  “你说出那串名字时，维尔太太没有再看钟楼；她第一次正眼看你……”
- 玩家随后形成“威廉被艾德蒙驱使”的结论，并请维尔太太一起合作；
- 最终结局事件：
  - `ending_id = ending_vale`
  - summary：“维尔太太终于承认自己每晚打开塔楼的门，并带你们走向钟腹。”

### 仍待补

- 信任条件目前只用于结局与钩子文本，还没有用于动态难度或 NPC 主动行为；
- 信任还没有衰减、背叛或修复机制；
- `trust_text` 只在钩子触发时选一次，尚未按信任变化实时改写已发生的叙事；
- 钩子与 NPC 关系的长期状态机仍未建立。

## 11. 第五版实现记录（2026-12-09）

### 已实现

- 钩子延迟后果：
  - `hook_events` 可选 `followup`；
  - `after_turns` 以回合计数，到期后在玩家下一次行动前结算；
  - 延迟后果支持 `san_loss` / `hp_loss` / `npc_id` / `npc_trust_delta` / `flags`；
  - 每条延迟后果只触发一次，写入 `hook_followups_fired`；
  - 玩家侧看到一条 `system.message`，故事 Agent 在下一段叙事中承接。
- 钩子状态机：
  - `hook_status`：`active` → `escalated` → `rescued` / `protected` / `abandoned` / `investigated`；
  - `hook_resolutions` 记录处理方式、角色、回合。
- 玩家明确处理钩子的工具 `hook_action`：
  - `approach`：`rescue` / `protect` / `abandon` / `investigate`；
  - 救援/保护写入 `hook_rescued:<field>` 与 `hook_rescued:<event_id>`；
  - 救援/保护会取消该钩子尚未触发的延迟后果；
  - `character.hook.resolved` 只进 DM 频道。
- 上下文暴露：
  - `world.hook_events` 只包含已经触发过的钩子；
  - 故事 Agent 因此知道 `event_id`，可以在玩家明确行动时调用 `hook_action`。
- 结局：
  - `ending_bond` 现在要求 `flag:hook_rescued:important_person`，不再只看“钩子发生过”与关键词。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 录音/怀表钩子触发后，延迟后果分别在后续回合触发：
  - 怀表：SAN 43 → 42；
  - 艾达：SAN 40 → 38（`1d2` 掷出 2）；
  - 钟楼：SAN 36 → 35；
- 玩家说“先救艾达”后，故事 Agent 调用 `hook_action`：
  - `status = rescued`；
  - 写入 `hook_rescued:important_person`；
  - 取消艾达钩子的待触发延迟后果；
- 玩家形成“威廉被艾德蒙驱使”的结论后，最终行动“先救出艾达”进入：
  - `ending_id = ending_bond`
  - summary：“你们先把被卷进仪式的人从钟楼带出来，再回头面对仍未散去的钟声。”

### 仍待补

- 延迟后果按回合而非世界时钟结算；玩家长期不行动时不会推进；
- 钩子状态机还没有跨章节持久化视图；
- `hook_action` 仍依赖故事 Agent 主动调用；
- 信任衰减、背叛与修复机制仍未建立。

## 12. 第六版实现记录（2026-12-09）

### 已实现

- `followup` 支持 `after_world_minutes`：
  - 以独立世界时钟 `world_clock_min` 计算到期；
  - 世界时钟由后台 `WorldClockWorker` 推进，不依赖玩家行动；
  - 同时保留 `after_turns`，内容可按需要选择时间尺度。
- 延迟后果到期判断：
  - 有 `due_world_clock_min` 时按世界时钟；
  - 否则按 `due_turn`；
  - 单人和主线场景都使用同一套判断。
- 钩子状态跨场景持久化：
  - 单独行动归队时合并 `hook_status`、`hook_resolutions`、`hook_meta`、`hook_pending`、`hook_events_fired`、`hook_followups_fired`；
  - 只合并 `hook*` flags，避免把单独场景的普通发现泄露给全队。
- 角色面板新增“钩子状态”：
  - 显示已触发钩子的对象与状态；
  - 状态文案：已触发 / 已升级 / 已救出 / 已保护 / 已放弃 / 已调查。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 钩子触发时世界时钟为 6，怀表延迟后果到期时间为 8；
- 玩家没有行动，世界时钟由后台推进到 11；
- 下一次行动前，怀表延迟后果自动触发：
  - SAN 41 → 40；
  - `hook_watch` 状态 `escalated`；
  - 艾达的回合制延迟后果仍保持 pending，未被世界时钟误触发；
- 玩家侧收到 `system.message`，DM 侧收到 `character.hook.followup`。

### 仍待补

- 世界时钟负责“到期”，实际结算仍在玩家下一次行动前；
- 玩家长期离线时，后台不会主动扣 SAN/HP，只会在回归时补算；
- `hook_action` 仍依赖故事 Agent 主动调用；
- 信任衰减、背叛与修复机制仍未建立。

## 13. 第七版实现记录（2026-12-09）

### 已实现

- run_sheet 新增可选 `npc_trust_policy`：

```json
{
  "decay_after_world_minutes": 20,
  "decay_amount": 1,
  "repair_trust": 2,
  "decay_text": "「{npc}」看你的眼神比之前更疏远了一些。"
}
```

- 信任衰减：
  - 只在主线状态上结算，避免单独场景副本重复扣；
  - 以 `npc_trust_last` 记录上次互动时的世界时钟；
  - 每经过 `decay_after_world_minutes`，信任下降 `decay_amount`；
  - 信任为 0 时不再扣负值；
  - 没有配置策略的模组不会衰减。
- 背叛：
  - 玩家对带 `npc_id` 的钩子执行 `abandon`；
  - 该 NPC 信任直接归零；
  - 写入 `npc_betrayed:<npc_id>` flag；
  - 发布 `npc.betrayed` DM 事件。
- 修复：
  - 背叛状态下，`npc_talk` 仍然可以提升信任；
  - 但信任未达到 `repair_trust` 前，NPC 不返回任何知识；
  - 达到阈值后清除 `npc_betrayed` flag，恢复知识分层；
  - 发布 `npc.trust_repaired` DM 事件。
- 互动时间：
  - `npc_talk` 与钩子信任变化都会刷新 `npc_trust_last`。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 玩家礼貌询问维尔太太，社交成功，信任 0 → 1；
- 当时世界时钟为 0，`npc_trust_last = 0`；
- 玩家没有继续互动，世界时钟推进到 20；
- 下一次行动前，信任自动从 1 → 0；
- DM 事件：`npc.trust_decayed`；
- 玩家侧消息：“「维尔太太」看你的眼神比之前更疏远了一些。”

### 仍待补

- 信任衰减只在主线场景结算，单独场景内的信任变化尚未合并回主线；
- 背叛目前只由“放弃钩子”触发，尚无主动敌对话术或 NPC 反击行为；
- 修复只依赖 `npc_talk` 成功，尚未支持道歉、赔偿等专门动作；
- NPC 信任还没有驱动主动行为或动态难度。

## 14. 第八版实现记录（2026-12-09）

### 已实现

- 单独场景状态副本新增 `npc_trust_last`；
- 归队时合并 NPC 信任：
  - 比较 `npc_trust_last`，只接受比主线更新的单独场景值；
  - 主线更新的值不会被旧场景副本覆盖；
  - 单独场景里修复的背叛会清除 `npc_betrayed:<npc_id>`；
  - 合并 `hook*` 与 `npc_*` flags，其余单独场景 flags 不泄露。
- 信任仍是主线共享关系：单独场景可以谈成关系，但不会各自维护一份独立世界。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 玩家连续四次单独向维尔太太交涉；
- 前两次 `persuade` 失败，信任保持 0；
- 后两次成功，单独场景内信任 0 → 1 → 2；
- 玩家发送公开行动归队后：
  - `scene_membership` 清空；
  - 主线 `npc_trust["mrs_vale"] = 2`；
  - `npc_trust_last` 一并带回。

### 仍待补

- 单独场景内的信任衰减仍未单独结算，统一由主线处理；
- 背叛目前只由“放弃钩子”触发；
- 修复只依赖 `npc_talk` 成功；
- NPC 信任还没有驱动主动行为或动态难度。

## 15. 第九版实现记录（2026-12-09）

### 已实现

- NPC 信任衰减改为：
  - 每次行动前先在**主线共享状态**上结算；
  - 单独场景不自己跑衰减，避免副本重复扣；
  - 单独场景行动前通过 `_sync_shared_npc_trust` 接收主线已 decay 的关系；
  - 主线时间戳更新时覆盖场景旧值，主线更新的背叛修复也会同步解除。
- 修正单独场景行动的状态来源：
  - 规划、工具执行、叙事上下文统一使用同步后的 `room_state`；
  - 不再使用场景创建时的旧 `solo_state` 作为 `state_override`；
  - 否则 `resolve_node` / `npc_talk` 会把旧的信任副本写回场景。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 玩家先与维尔太太建立信任 2；
- 世界时钟到 20，主线信任 2 → 1；
- 世界时钟到 60，主线信任 1 → 0；
- 玩家在单独场景中行动：
  - 单独场景信任从旧副本 2 更新为 0；
  - 单独场景 `npc_trust_last = 60`，与主线一致；
  - `npc.trust_decayed` DM 事件记录两次衰减。

### 仍待补

- 单独场景内的信任变化仍由归队时合并，不在场景内独立衰减；
- 背叛目前只由“放弃钩子”触发；
- 修复只依赖 `npc_talk` 成功；
- NPC 信任还没有驱动主动行为或动态难度。

## 16. 第十版实现记录（2026-12-09）

### 已实现

- `GameContext` 新增 `shared_state`：当前行动的主线共享状态。
- 新增统一写入口 `_write_npc_trust`：
  - 写主线 `npc_trust` / `npc_trust_last`；
  - 镜像当前场景；
  - 支持 `flags_add` / `flags_remove`；
  - 保存 main 与 scene。
- 写穿路径：
  - `npc_talk` 的信任变化；
  - 钩子后果的 `npc_trust_delta`；
  - 放弃钩子的 `npc_betrayed`；
  - 修复时的背叛 flag 清除。
- 归队合并 `_merge_solo_scene` 保留为兼容/兜底，不再是正常路径的唯一写入点。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 主线信任此前已衰减到 0；
- 玩家连续三次单独成功交涉：
  - 第一次 0 → 1；
  - 第二次 1 → 2；
  - 第三次 2 → 3；
- 全程没有发公开行动归队；
- 主线状态立即变为 `npc_trust = {"mrs_vale": 3}`；
- 单独场景视图同步为 3，`npc_trust_last = 64`；
- 说明关系已经写穿共享世界，不再依赖归队合并。

### 仍待补

- 多场景并发写同一 NPC 时仍以世界时钟时间戳为准，尚无版本号；
- 背叛目前只由“放弃钩子”触发；
- 修复只依赖 `npc_talk` 成功；
- NPC 信任还没有驱动主动行为或动态难度。

## 17. 第十一版实现记录（2026-12-09）

### 已实现

- 信任版本号：
  - `_write_npc_trust` 每次写入递增 `npc_trust_seq`；
  - 每个 NPC 写 `npc_trust_rev`；
  - 合并与场景同步先比世界时钟，再比版本号，解决同一分钟并发写入。
- 更多背叛触发：
  - `betrayal.on_abandon_hook`：放弃带 `npc_id` 的钩子；
  - `betrayal.on_critical_failure`：敌对方式（默认 `intimidate`）大失败；
  - `betrayal.on_trust_zero`：信任衰减到 0。
- 修复动作：
  - 新增 `npc_repair` 工具；
  - `approach` 来自 `npc_trust_policy.repair_actions`；
  - 支持 `apologize` / `compensate` / `favor`；
  - `compensate` 可要求并消耗 `item_id`；
  - 达到 `repair_trust` 后清除 `npc_betrayed`。
- NPC 主动行为：
  - `npc_trust_policy.behaviors` 按 `min_trust` / `max_trust` 选择行为；
  - 信任跨过阈值时发布 `npc.behavior` 与玩家可见消息；
  - `world.npcs` 增加 `behavior` / `behavior_text`。
- 动态难度：
  - `social_modifiers` 在高信任时给奖励骰，低信任时给惩罚骰；
  - 结果写入 `npc.talk` 的 `check_modifier`。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 信任衰减到 0：
  - `npc.betrayed`，`reason = trust_zero`；
  - 行为切换为 `cold`；
  - 后续 `npc_talk` 带 `penalty_dice: 1`，且背叛未修复前不返回知识。
- 道歉修复：
  - 第一次 `npc_repair apologize`：信任 0 → 1；
  - 第二次：1 → 2，`repaired = true`，背叛 flag 清除。
- 高信任：
  - 信任达到 3，行为切换为 `ally`；
  - 下一次 `npc_talk` 带 `bonus_dice: 1`。
- 并发版本号由单元测试覆盖：世界时钟相同、版本号更高者胜出。

### 仍待补

- 行为 flag 尚未接入结局条件；
- 信任归零背叛在部分故事里可能过于严厉，需要按内容包调参；
- 赔偿消耗道具目前复用 `use_item`，还没有专门的“赠予”语义；
- NPC 主动行为仍以提示与对话为主，尚未驱动独立行动。

## 18. 第十二版实现记录（2026-12-09）

### 已实现

- 行为 flag 同时写入：
  - 通用名：`npc_ally` / `npc_hostile`；
  - NPC 专属名：`npc_ally:<npc_id>` / `npc_hostile:<npc_id>`。
- 行为切换时清理该 NPC 的旧行为 flag，避免高信任回落后仍保留 `npc_ally`。
- 结局接入：
  - 预设新增 `ending_vale_ally`：`flag:knows_william_source` + `flag:npc_ally:mrs_vale`；
  - 生成式 `ending_ally` 增加 `flag:npc_ally:informant` 路径。
- NPC 主动事件 `npc_events`：
  - 数据字段：`npc_id`、`min_trust` / `max_trust`、`at_world_minutes`、`condition`、`text`、`flags`；
  - 由世界时钟推进触发；
  - 事件先于信任衰减结算，看到的是该时刻的信任；
  - 记录 `npc_events_fired`，只触发一次；
  - 发布 `npc.event` DM 事件与玩家可见消息。
- 预设新增：
  - `vale_ally_warning`：信任 ≥3 且世界时钟 ≥10，维尔太太交出塔楼钥匙；
  - `vale_hostile_lock`：信任 0、钩子已触发且世界时钟 ≥15，塔楼反锁。
- 生成式故事新增 `informant_ally_help`。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 信任从 0 升到 3：
  - 行为 `cold` → `ally`；
  - flags 出现 `npc_ally` 与 `npc_ally:mrs_vale`；
- 世界时钟推进到 20 后下一次行动：
  - `npc.event = vale_ally_warning`；
  - 文本：“维尔太太在走廊尽头等你，把塔楼的钥匙塞进你手里。”
  - flags 增加 `vale_helped`。

### 仍待补

- 主动事件目前仍是“消息 + flag”，还没有直接改变场景物件或 NPC 位置；
- `ending_vale_ally` 仍需玩家在钟楼触发结局；
- 信任归零背叛的严格度仍需按内容包调参；
- 赔偿消耗道具仍复用 `use_item`。

## 19. 第十三版实现记录（2026-12-09）

### 已实现

- `npc_events` 新增直接改变场景的字段：
  - `grant_item`：发放个人或公共道具；
  - `move_npc`：更新 `npc_positions`；
  - `reveal_zones`：把区域加入 `visible_zones`。
- 道具发放复用引擎 `grant_item`：
  - 个人道具进个人背包；
  - 公共关键道具绑定当前节点，保证可见性；
  - 发放失败只写 DM 事件，不阻断行动。
- 上下文：
  - `world.npcs[].position` 暴露 NPC 当前区域；
  - `npc.event` 事件记录 `npc_position` / `revealed_zones` / `granted_item`。
- 内容：
  - 预设 `vale_ally_warning`：发放“塔楼钥匙”、把维尔太太移到塔楼、揭开塔楼区域；
  - 预设 `vale_hostile_lock`：把维尔太太移到塔楼；
  - 生成式 `informant_ally_help`：发放“地址纸条”。

### 真实验收

真实 `deepseek-flash`，预设《黑鸦堡的雨夜》，威廉·哈珀：

- 信任升到 3；
- 世界时钟推进到 20 后下一次行动触发 `vale_ally_warning`；
- 结果：
  - 公共道具“塔楼钥匙”创建成功，`container = public`，绑定 `kn_01`；
  - `npc_positions = {"mrs_vale": "tower_room"}`；
  - `visible_zones = ["tower_room"]`；
  - `npc.event` payload 同时记录位置、区域与道具；
  - 事件看到的是衰减前的信任 3，随后关系正常冷却。

### 仍待补

- 地图 token 尚未渲染 NPC 位置；
- 区域揭示只对主线可见性生效，单独场景地图仍需单独同步；
- 主动事件还不能锁门/解锁或修改节点状态；
- 赔偿消耗道具仍复用 `use_item`。

## 20. 第十四版实现记录（2026-12-09）

### 已实现

- `MapTokenView` 新增 `kind`：`player` / `npc`。
- 地图构建新增 NPC token：
  - 来源 `npc_positions`；
  - id 为 `npc_<npc_id>`；
  - 只渲染在已可见区域，避免泄露未探索地点。
- 主线 `visible_zones` 现在与场景 `visible_zones` 一起参与区域可见性。
- 前端：
  - 普通地图与分头场景地图都按 `kind` 渲染；
  - NPC token 使用虚线边框样式；
  - 静态资源版本提升到 `20261209-17`。

### 真实验收

真实房间（预设《黑鸦堡的雨夜》）：

- `npc_positions = {"mrs_vale": "tower_room"}`；
- `visible_zones` 含 `tower_room`；
- 房间视图 `map.tokens` 返回：
  - `player`：你们，`tower_room`；
  - `npc_mrs_vale`：维尔太太，`tower_room`，`kind = npc`；
- `tower_room` 区域 `visible = true`；
- 前端 JS 语法检查通过。

### 仍待补

- NPC token 还没有头像与独立样式图标；
- 单独场景地图尚未单独同步 NPC 位置；
- 主动事件还不能锁门/解锁或修改节点状态；
- 赔偿消耗道具仍复用 `use_item`。

## 21. 第十五版实现记录（2026-12-09）

### 已实现

- `MapTokenView` 新增 `avatar_url`。
- 玩家 token：
  - 使用当前查看者角色卡的 `avatar`；
  - 地图上以头像 + 名字渲染。
- NPC token：
  - 从 `run_sheet.npcs[].avatar` 读取头像；
  - 内容包预置的 scene token 与 `npc_positions` 合并，避免重复 token；
  - NPC 使用 `kind = npc` 与独立样式。
- 新增头像资源：
  - `avatar-housekeeper.svg`（维尔太太）；
  - `avatar-informant.svg`（生成式知情者）。
- 前端：
  - 新增 `buildMapTokenChip`，统一渲染头像、名字与 NPC 样式；
  - 普通地图、分头场景地图、逐格移动动画都复用；
  - 静态资源版本提升到 `20261209-18`。

### 真实验收

真实房间（预设《黑鸦堡的雨夜》，威廉·哈珀）：

- `vale_ally_warning` 触发后：
  - `player` token：头像 `/static/images/avatar-detective.svg`，位置 `tower_room`；
  - `npc_mrs_vale` token：头像 `/static/images/avatar-housekeeper.svg`，位置 `tower_room`，`kind = npc`；
- 两个头像资源均返回 HTTP 200；
- 前端 JS 语法检查通过。

### 仍待补

- 旧房间的内容快照没有 NPC 头像字段，需要新房间才生效；
- 多人同房时地图只显示查看者自己的头像；
- 单独场景地图尚未单独同步 NPC 位置；
- 主动事件还不能锁门/解锁或修改节点状态。

## 22. 第十六版实现记录（2026-12-09）

### 已实现

- 旧房间内容回填：
  - 新增 `refresh_room_content_views()`；
  - 启动时按当前内容包回填 `run_sheet.npcs[].avatar`；
  - 只回填展示字段，不改变剧情、节点与数值。
- 地图显示所有玩家：
  - 每个非 GM 成员生成 `player_<profile_id>` token；
  - 名称取角色名，头像取角色卡 `avatar`；
  - 主地图隐藏正在单独行动的玩家；
  - 分头地图只显示同一场景参与者；
  - 网格地图保留内容包坐标，不拆 token。
- 迷雾按玩家单独计算：
  - `player_visible_zones` 记录每个玩家走过的区域；
  - 主线与单独场景节点推进都会写入；
  - 地图可见性 = 公共 reveal + 场景 reveal + 当前玩家自己的区域。
- 前端仍使用 `buildMapTokenChip`，多玩家 token 自动带头像。

### 真实验收

真实旧房间（创建于 NPC 头像字段加入之前）：

- 服务重启后启动回填生效；
- 地图 token：
  - `player_81`：威廉·哈珀，头像 `/static/images/avatar-detective.svg`，位置 `tower_room`；
  - `npc_mrs_vale`：维尔太太，头像 `/static/images/avatar-housekeeper.svg`，位置 `tower_room`，`kind = npc`；
- 玩家 token 不再是聚合的“你们”，而是具名角色 token。

### 仍待补

- 网格地图尚未按成员拆分 token；
- 旧房间只回填头像，其他展示字段仍需单独迁移；
- 单独场景地图的 NPC 位置仍需单独同步；
- 主动事件还不能锁门/解锁或修改节点状态。
