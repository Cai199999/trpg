# 2026-12-17 P4 CoC 打磨验收：AI 辅助 KP 真实模型升级

> 计划来源：`docs/memory/2026-12-16_followup_evolution_plan_v5.md` 第十四节（P4，2026-12-17 启动）。  
> 验收模型：真实 `deepseek-flash`（`LLM_PROVIDER=openai_compatible`，非 mock）。  
> 回归：全量测试 **914 passed**；分层检查 **PASS**（11 层 / 138 app 模块 / 0 未归属）。

## 一、P4 计划已固化
- 在 v5 演进文档新增第十四节：P4-1 AI 辅助 KP 升级、P4-2 CoC 多人 + AI 辅助 KP 真实模型验收、P4-3 CoC 规则缺口清点、P4-4 CoC 模组库扩充、P4-5 共享 Redis 实连与预生成持久化。
- 主线明确聚焦 CoC 打磨，DnD/custom 暂不扩功能，保留平台共用能力。

## 二、P4-1 AI 辅助 KP 升级（已完成首版）

### 实现
- 配置新增（`.env.example` 同步）：
  - `GM_ASSIST_LLM_ENABLED=true`（默认启用；mock 测试环境走规则摘要）
  - `GM_ASSIST_MODEL`（默认主模型）
  - `GM_ASSIST_MAX_TOKENS=2048`
  - `GM_ASSIST_HISTORY_LIMIT=12`
- LLM 阶段：
  - `openai_compat` 新增 `phase="gm_assist"` 系统指令：要求 2–4 条具体可执行建议（NPC 反应、调查引导、节奏/风险、备选分支与后果），不替玩家行动、不直接输出公开叙事、不把 KP 机密建议公开给玩家、不复述内部节点 ID/工具名；输出 `{"narration": "..."}`；
  - 支持 `gm_assist_model` 与 `gm_assist_max_tokens` 独立预算。
- `GameService.gm_assist` 重构：
  - 先在短事务内组装 KP 上下文：当前节点/引导/场景卡/拍数、后续节点、已发现线索、NPC 目标与秘密、暗线线程、仅 `story_injection=kp` 的角色资料、最近叙事、`case_facts`/`gm_truth`、会话历史与 KP 当前提问；
  - 在事务外调用真实 LLM，避免网络调用占用数据库事务；
  - 成功：`from=llm_kp_assist`，事件记录 usage；失败/空返回：显式前缀“（AI 辅助模型暂不可用，以下为规则摘要）”并记 `from=story_assist_fallback`、`llm_error`，不伪装成模型建议；
  - 保留确定性规则摘要作为 mock/降级路径；原有 `assist_seq` 采纳率与 `gm.assist` dm 频道事件不变；
  - 前端 GM 辅助面板标签改为“KP 助手”，沿用 KP Agent 反馈控件。
- 新增 `tests/test_kp_assist.py` 覆盖：
  - 真实 LLM 路径上下文与事件/usage 记录；
  - LLM 失败显式降级标记与错误记录；
  - `phase=gm_assist` 提示词/预算/模型选择。

### 真实模型验收（`scripts/coc_kp_assist_acceptance.py`）
- 新库：`data/coc_kp_assist_acceptance_20261217.db`；`coc7e / core_coc7e / the_sleepless_castle`（黑鸦堡的雨夜）；人类 KP + 1 名玩家（艾达·莫罗），`dm_mode=true`。
- 开局 4.37s；真实模型行动 1 回合 9.01s，无错误，当前节点 `kn_01`。
- KP 提问：“玩家刚在大厅调查旧钟和画像。作为 KP，我下一步怎样推进更自然，同时保持压迫感？”
- AI 辅助结果：
  - `source=llm_kp_assist`，耗时 3.42s；
  - tokens：prompt 3827 / completion 224 / total 4051（reasoning 38）；
  - 建议内容具体引用当前场景与 NPC：用“雨还在下”做计时器、脚印水光变淡、让维尔太太被问画钉时回避“旧主人”、旧钟擦痕水渍、给出分支与节奏建议，符合不替玩家决定的约束；
  - 事件 `gm.assist` 为 `dm/dm` 频道，`from=llm_kp_assist`。
- 采纳与反馈链路：
  - GM 将建议改写后发送到桌面，`assist_seq=18`；
  - `gm_assist_queries=1 / gm_narrations=1 / assist_adoption_rate=1.0`；
  - KP 反馈写入 `agent:kp_agent:gm-assist-18`，score 5，原因 `helpful`，备注“KP 辅助建议可执行”。
- 产物：`data/golden/eval/coc_kp_assist_acceptance_20261217.json`。

## 三、CoC 称呼统一：所有 DM/GM 改为 KP
- 新增 `app/domain/mode_labels.py`：按规则集/模式返回主持人称呼（CoC=KP、DnD=DM、自定义=GM）；
- 覆盖 CoC 可见与提示链路：
  - 消息视图角色：`KP` / `KP 密语`（不再返回 `GM` / `GM 密语`），前端统一 `displayMessageRole` 兼容旧数据；
  - 系统提示词：CoC `__GM__` 全部替换为 `KP`，`tool_guidance` 残留占位符修复；GM 辅助阶段按模式使用 KP/DM/GM；三模式背景、生成故事草稿/确认方向、故事筹备、房间审批/道具/频道错误提示、角色卡暗线字段、印章/暗线私聊提示等均按模式输出 KP；
  - 检索召回 role、AI 辅助事件 author_name、Agent 登记名称同步；GM 辅助面板标题按模式显示 `KP 助手 / DM 助手 / GM 助手`；
  - 内部提示中与模式无关的 GM/DM 措辞统一中性化为“主持人”。
- 新增单测覆盖：CoC system prompt 不含 GM/DM、角色形态暗线标签为 KP、房间消息角色为 KP、跨模式标签映射正确。

## 四、P4-2 CoC 多人与 AI 辅助 KP 真实模型验收
`scripts/coc_multiplayer_acceptance.py`，新库 `data/coc_multiplayer_acceptance_20261217.db`，真实 `deepseek-flash`：

### 场景 A：人类 KP + AI 辅助 + 2 名真人玩家
- CoC7e 黑鸦堡的雨夜，`dm_mode=true`，玩家二（威廉）/玩家三（艾达）；开局 5.35s；
- 越序行动被拒绝：`NOT_YOUR_TURN`，记录 `turn.violation` 1 条；
- 两位玩家依次真实行动（22.51s / 9.71s）均无错误，行动作者为“验收玩家二/三”，当前节点推进到 `kn_02`；
- AI 辅助 KP：`source=llm_kp_assist`，建议具体（引导上楼、镜厅倒影节奏、暗骰观察等），采纳率 1.0；
- KP 称呼：玩家视图消息角色为 `KP / KP 密语 / 系统 / 玩家`，`has_gm_or_dm_role=false`，`gm_secret_roles=["KP 密语"]`。

### 场景 B：AI 主持 + 2 名真人玩家 + AI 同伴
- CoC7e 黑鸦堡的雨夜，`dm_mode=false`，威廉 + 艾达 + AI 同伴卢卡斯；开局 9.64s；
- 两位玩家真实行动（10.72s / 10.26s）无错误，当前节点推进到 `kn_03`；
- AI 同伴提出提议 1 条（测量脚印尺码/来源），房主采纳后真实执行，产生 AI 消息 2 条、节点结算 1 次；无越权直接执行。
- 已知：本场景出现 1 条 `narration.flagged`，后续可继续抽查。

### 场景 C：分头场景 / 私密线索 / 暗线隔离（补充验收）
脚本 `scripts/coc_isolation_acceptance.py`，新库 `data/coc_isolation_acceptance_20261217.db`，真实 `deepseek-flash`：

- 分头场景：玩家一执行 `visibility=solo` 行动（10.91s，无错误），共享节点保持 `kn_01` 不变；
  - 玩家一看得到行动与单独叙事，玩家二视图/可见事件均看不到该行动与单独叙事；
  - 产生独立 solo 场景归属（`solo:1:...`）。
- 暗线隔离：玩家一打开暗线线程并走真实模型私聊/回复；
  - 玩家一可见事件有 `gm.message`，玩家二不可见；
  - 玩家一暗线原文不出现在玩家二事件流与上下文中；玩家二 `context.secret=[]`、`secret_thread=None`；
- 顺带修复隔离缺陷：`ContextService.build` 未传 `actor_character` 时优先按 `viewer_profile_id` 解析查看者角色卡，避免误用房间第一张角色卡而把他人 `secret_line` 带入上下文；新增回归断言。

## 五、后续 P4 待办
- P4-2 可继续补：AI 主持场景逐条建议人工/LLM 抽查与更多分头/暗线组合场景；
- P4-3：CoC 7e 规则缺口清点（战斗/法术/幸运/成长/推骰等）；
- P4-4：CoC 模组库扩充到每档 3–5 个；
- P4-5：共享 Redis 前缀登记/授权确认后实连与预生成持久化。

## 六、P4-3 缺口清点修正与花幸运/推骰实现（2026-12-17）

### 口径修正（按用户确认）
- **疯狂持续与恢复**：核对 `app/domain/coc_madness.py`、`app/tools/registry.py`、`app/application/adventure_settlement_service.py`、`docs/spec/49_san_mythos_lifecycle.md` 与 12-09 发布记录：
  - 已有：bout 表的 `duration_min` 数据、短暂/长期/永久疯狂触发、conditions/flags/事件、永久疯狂冒险结束结算固化；
  - 未见：代码中没有按世界时钟/回合自动到期、精神分析治疗、SAN 恢复或长期疯狂恢复流程；`docs/spec/49` 与旧发布记录均把“自动倒计时/恢复”列为仍待补；
  - 清点文档已改为“已有表数据与触发，运行时结算待确认口径”，不再写成完全未做；若用户指其他实现位置，再按其核对。
- **职业与建卡**：职业在当前设计里是代号/倾向标签，不是职业等级或强制职业树；建卡属性优先。角色 Agent 已有按职业/背景关键词分配属性倾向（`character_agent_service._apply_attribute_plan`，主属性 45%/次属性 25%）、点数预算约束 `_fit_room_points` 与技能预算建议 `_suggest_skills`。清点文档已移除“职业只有 10 个”的 P0 缺口，只保留年龄/信用/资产/高端伤害加值等可选小项。

### 已实现：花幸运与推骰（P0-1/P0-2）
- 规则层 `app/rulesets/coc7e/checks.py`：
  - `luck_spend_quote`：仅普通失败的技能/属性检定，按 `roll - target` 计算费用并返回 `affordable`；大失败/特殊检定不开放；
  - `pushable_check`：仅普通失败的公开技能检定可推，大失败不可推。
- 检定工具 `coc_check` / `coc_hidden_check`：
  - 结果 payload 增加 `check_id / turn_id / actor_member_id / hidden / luck_spend / pushable`（暗骰不开放补救）；
  - 保留奖励/惩罚骰与难度参数供推骰重掷。
- 新工具：
  - `coc_spend_luck`：按报价经效果账本扣幸运并记 `check.luck_spent`，把结果改为常规成功；一次检定仅可补救一次；幸运不足拒绝；
  - `coc_push_check`：必须提供 `approach` 新方法，重掷同技能同难度并记 `check.pushed`；同一次检定仅一次；失败事件标记 `consequence_required` 与更严重后果提示；与花幸运互斥。
- 规划上下文与提示：
  - `ContextService` 增加 `recent_check`（最近一次仍可补救的失败检定与费用/是否付得起/可推骰；花幸运或推骰后清空）；
  - 规划阶段明确提示可补救条件，要求模型按玩家明确请求调用对应工具，不直接旁白改判；
  - 新工具加入通用工具说明，任何意图下保留描述。
- 测试：新增 `tests/test_coc_luck_push.py`（7 用例：规则报价/payload、花幸运成功与重复拦截、大失败/幸运不足拒绝、推骰失败/成功/参数缺失、`recent_check` 上下文与清空）。

### 真实模型验收（`scripts/coc_rules_acceptance.py`）
- 模型：`deepseek-flash`（非 mock）；场景：CoC7e 黑鸦堡的雨夜，新房间 `room_id=84`，角色艾达·莫罗；
- 花幸运：真实行动 `spot_hidden` 失败（掷出 43 / 目标 35）后，模型调用 `coc_spend_luck`，扣 8 点幸运（45→37），结果改为常规成功（`check.luck_spent`，`success=true`）；
- 推骰：真实行动 `listen` 失败（掷出 78 / 目标 45）后，模型调用 `coc_push_check`，提供新方法并重掷，仍失败（`degree=failure`），事件返回 `consequence_required=true` 与更严重后果提示；KP 叙事给出钟壳齿轮卡死、被 NPC 听到声响的严重代价；
- 产物：`data/golden/eval/coc_rules_acceptance_20261217.json`（`passed=true`）。

### 回归
- 全量测试：**921 passed**；分层检查：**PASS**（11 层 / 138 app 模块 / 0 未归属）。

### P4-3 下一步
- 继续补 P0-3/4：战斗闪避/反击对抗、护甲参与伤害、贯穿/大成功效果、重伤 CON 保持意识、濒死恶化、急救次数与限制、医学/手术区分；
- P0-5 疯狂运行时持续/恢复需先确认用户记忆中的实现位置；未确认前不重做已有表数据与触发；
- P4-4 模组扩充、P4-5 共享 Redis 前缀授权后实连。

## 七、P4-3 战斗简化回合制与重伤/濒死链（2026-12-17）

### 范围（用户确认）
- 战斗做**简化版回合制**，保留通用经验供后续 DnD 复用；
- **护甲不做**（现有护甲字段保留展示，不参与减伤）；
- 重伤/濒死链做简化版。

### 实现
- 通用战斗状态机 `app/domain/combat.py`（规则无关，已登记 L3 层）：
  - 参与者字段：id/name/side/kind/initiative/hp/max_hp/conditions/defeated/data；
  - 先攻降序、稳定同值排序、回合推进、跳过倒下者、轮次递增、双方存活判定与结束结果；
  - 后续 DnD 可直接复用该状态结构，只替换规则集适配（先攻/AC/攻击/豁免）。
- CoC 适配 `app/rulesets/coc7e/combat.py`：
  - 敌方简化默认配置 `DEFAULT_ENEMY_PROFILE`（hp/dex/attack_skill/dodge/damage/skill，可在工具有逐个覆盖）；
  - `resolve_opposed_attack`：攻击对目标闪避做对抗检定，攻击成功且对抗获胜才命中；命中掷伤害并加近战伤害加值，火器不加伤害加值；
  - 重伤/濒死参数 `COMBAT_RULES`：每轮濒死损失 1、急救回复 1。
- 新工具与改造：
  - `coc_combat_start`：创建队伍+敌人战斗记录，按 DEX 排先攻；若敌人先手自动结算敌方回合直到玩家回合；
  - `coc_attack`：未开战保留旧单次检定；战斗中必须指定 target，只允许当前行动者行动，命中扣血并推进回合，敌方回合自动结算；
  - `coc_combat_end_turn`：结束当前玩家回合（跨过攻击），`defend=true` 防御姿态使下一次被攻击闪避 +1 奖励骰；
  - `coc_combat_end`：逃脱/收场结束战斗；
  - `coc_first_aid` 独立处理器：每次受伤只能一次（新伤重置）；非濒死回复 1 HP；濒死目标由队友急救检定成功稳定；
  - `coc_death_save`：成功移除濒死并加稳定/昏迷；失败加死亡；
  - `_apply_combat_conditions`：重伤触发 CON 保持意识检定（失败昏迷），HP 0 进入濒死/昏迷；濒死回合累计达到最大 HP 判定死亡；
  - `_scene_state` 改为深拷贝，修复嵌套 combat 状态原地修改后 SQLAlchemy 不落库的问题。
- 上下文与提示：
  - `ContextService` 增加 `combat` 摘要（轮次、当前行动者、双方 HP/状态），规划阶段明确按当前行动者用 `coc_attack` / `coc_combat_end_turn`；
  - 系统提示渲染简化战斗规则与工具指引；新战斗工具加入通用工具说明；
  - `coc_attack` 的 weapon 参数找不到角色卡武器时按 skill/damage 或默认徒手回退，不把“拳头”等语义描述升级为失败。

### 测试
- `tests/test_coc_combat.py` 新增 10 用例：
  - 通用回合/先攻/轮次/结束结果；
  - 开战与越回合拒绝；
  - 对抗闪避命中/伤害/敌方自动回合/状态落库；
  - 防御姿态奖励骰；
  - 击杀最后敌人结束战斗；
  - 显式结束战斗持久化；
  - 重伤 CON 失败昏迷与濒死；
  - 急救每次受伤一次/新伤重置；
  - 队友急救稳定濒死；
  - 对抗攻击规则辅助函数。

### 真实模型验收（`scripts/coc_combat_acceptance.py`，`deepseek-flash`）
- 新房间 `room_id=93`，CoC7e《十三声钟响》记者艾琳·布莱克；`passed=true`。
- 回合制战斗：
  - 第一次真实行动模型调用 `coc_attack`（拳头/格斗）未命中；暴徒自动回合未命中；
  - 第二次真实行动模型调用 `coc_attack` 命中，伤害 10（暴徒 HP 15→5）；暴徒自动回合命中玩家，伤害 3；战斗轮次推进；
  - 显式 `coc_combat_end(outcome=resolved)` 正常结束并持久化。
- 重伤/急救/濒死：
  - 轻微伤害后真实行动模型调用 `coc_first_aid` 回复 1 HP（HP 5→6）；再次要求急救时模型正确叙述无法重复，未产生第二次治疗事件，`first_aid_used=true`；
  - 单次伤害 6 ≥ 半血阈值 5 触发 `combat.major_wound`，CON 掷出 98/55 失败 → `重伤`+`昏迷`，HP 归零进入 `濒死`，`lifecycle_status=dying`；
  - 真实行动模型调用 `coc_death_save`，CON 成功 → 移除 `濒死`，加 `稳定`/`昏迷`，`lifecycle_status=stable`。
- 产物：`data/golden/eval/coc_combat_acceptance_20261217.json`。

### 回归与边界
- 全量测试：**931 passed**；分层检查：**PASS**（11 层 / 140 app 模块 / 0 未归属）。
- 明确不做：护甲减伤；贯穿/大成功额外效果；火器射程/装填/故障；近战 maneuver；多目标；医学/手术区分。
- P4-3 下一步：P0-5 疯狂运行时持续/恢复口径确认；P4-4 模组扩充；P4-5 Redis 前缀授权后实连。

## 八、战斗与重伤/濒死玩家侧 HUD（2026-12-17）

- 后端会话视图：
  - `GameRepository.build_view` 把 `state["combat"]` 替换为 `combat_summary` 脱敏摘要（轮次/当前行动者/双方 HP/状态），不向前端下发敌方内部 `data` 与完整持久化结构；
  - 为当前玩家附加 `combat.viewer`（combatant_id、is_current、hp/max_hp、conditions、lifecycle_status、first_aid_used），仅当玩家确有参战角色时返回；
  - `SessionView.self_status` 始终向玩家返回自身 HP/状态/急救标记（含战斗外），用于濒死/重伤提示与快捷入口；
- 前端 `app/static/index.html` + `app/static/app.js` + `app/static/style.css`：
  - 新增战斗 HUD（`#combat-hud`）：显示“简化回合制战斗 · 第 N 轮”、当前行动者/你的回合/等待队友；
  - 战斗参与者列表：我方/敌方标签、当前行动者高亮、HP 条、重伤/濒死/昏迷/死亡与普通状态标签；
  - 自身状态提示：死亡/濒死/昏迷/重伤不同提示条；战斗外出现重伤/濒死等状态时 HUD 仍会以“角色状态”形式显示提示与操作入口；
  - 快捷操作：
    - 濒死时显示“进行死亡豁免”，发送死亡豁免行动；
    - 自己回合可“防御并结束回合”；
    - 自己回合可对濒死队友“急救 [名字]”；
    - 自己回合且未用过急救、生命值未满时可“给自己急救”；
  - 操作按钮在选择不合法或发送中禁用；GM 只读查看战斗状态。
- 测试：`tests/test_coc_combat.py` 新增会话战斗摘要/玩家视角测试与前端资产测试；`node --check app/static/app.js` 通过。
- 回归：全量测试 **933 passed**；分层检查 **PASS**（11 层 / 140 app 模块 / 0 未归属）。

## 九、P0-5 疯狂运行时持续/恢复（2026-12-17）

### 实现
- `app/domain/coc_madness.py`：
  - 新增 `RECOVERY_RULES`（治疗间隔 1440 世界分钟、SAN 恢复 `1d3`）；
  - `schedule_bout` 为短暂疯狂写入 `started_world_clock_min` / `expires_world_clock_min = started + duration_min`；
  - `bout_expired` 按世界时钟判断到期。
- 新增 `app/application/madness_service.py`（L5）：
  - `expire_for_room` 清理到期 `临时疯狂（…）`、`madness.temporary` 与 `temporary_insanity`/`bout:*` flags，写 `sanity.bout_ended` 与 `madness.history`；
  - `sync_state_flags` 按角色卡实际状态修正房间 flags（避免残留）。
- 到期结算接入：
  - 后台 `WorldClockWorker.run_once` 世界时钟推进后；
  - `GameService.act` 每回合开始时（在无效回合快照之前，到期恢复不会被回滚）；
  - `GameService._build_view` / 会话读取时；
  - 工具层节点 pacing / 大失败推进世界时钟后。
- `coc_psychoanalysis` 新工具：
  - 对自身/队友做 `psychoanalysis` 检定；每 1440 世界分钟一次；
  - 成功清除 `madness.indefinite` 与 `长期疯狂（…）`、同步 flags，并按 `1d3` 恢复 SAN（不超上限）；
  - 失败仅记录尝试与冷却；永久疯狂/死亡拒绝治疗；
  - 事件 `sanity.therapy`，SAN 变化另记 `state.changed(field=sanity)`。
- 顺带修复：理智检定扣 SAN 后，疯狂判定使用检定前旧 sheet 导致 SAN 损失被覆盖的问题——检定效果写回后刷新 sheet。

### 测试
- 新增 `tests/test_madness_runtime.py` 3 用例：
  - 短暂疯狂在世界时钟到期前保留、到期后移除条件/flag/状态并写历史与事件；
  - 精神分析成功清除长期疯狂并恢复 SAN、冷却拦截同日重复、推进 1440 分钟后可再次用于 SAN 恢复；
  - 永久疯狂拒绝精神分析。

### 真实模型验收（`scripts/coc_madness_acceptance.py`，`deepseek-flash`）
- 新房间 `room_id=95`，CoC7e《黑鸦堡的雨夜》，艾达·莫罗（SAN 65）；`passed=true`。
- 短暂疯狂：两次理智损失 7 触发 `临时疯狂（逃跑，5 分钟）` 与 `长期疯狂（反复噩梦）`；时钟 4 分钟时仍存在，时钟 5 分钟到期后移除临时疯狂，保留长期疯狂，产生 `sanity.bout_ended`。
- 精神分析：真实模型行动调用 `coc_psychoanalysis` 成功，清除长期疯狂并恢复 3 点 SAN（51→54），条件清空，写入 `madness.history` 与 `sanity.therapy`。
- 产物：`data/golden/eval/coc_madness_acceptance_20261217.json`。

### 回归
- 全量测试：**936 passed**；分层检查：**PASS**（11 层 / 141 app 模块 / 0 未归属）。
- 仍待补：恐惧症/躁狂单独触发检定、神话典籍/怪物 SAN 损失表、长期护理/住院等更细治疗流程。
