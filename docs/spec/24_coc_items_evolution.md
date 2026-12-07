# CoC 平台道具与效果演进（设计草案）

> 版本：v0.2（2026-12-07）  
> 状态：3A/3B/3C 主要能力已落地；3D 账号资产部分落地；**CoC 先行**；含归属/可见性/永久性/迁移口径修订  
> 定位：把局内道具、关键道具、条件与效果账本落到当前 CoC 平台。  
> 相关：`20_items_backpack_effects.md`、`21_state_effects_ledger.md`、
> `22_story_generation_and_guidance.md`、`16_context_memory_retrieval.md`、
> `12_nodes_difficulty_reconnect.md`、`09_eval_design.md`

## 0. 结论

可行，而且应该先在当前 CoC 平台推进，不等自定义模式。

但要只做 CoC 真正需要的子集：

- **先做**：局内背包、公共背包、`key_item`、`session_item`、效果账本、
  条件（condition）、节点伴生发放、退出回滚；
- **后做**：账号级仓库/背包、`persistent_item`、Item Agent 生成、
  跨规则集复用。

两个关键修正：

1. **CoC 的“特质”不是 D&D 的 feat**，而是 condition：临时疯狂、恐惧症、
   重伤、中毒、诅咒、失血等。它应有来源、生命周期（`scope`）、可否移除，
   而不是永久属性加成。
2. **随机 1–10 属性不适合 CoC 的百分制**。CoC 属性是 1–99 的百分值，
   一次 ±10 足以改变整张卡。CoC 道具效果应优先使用小步固定值或骰子
   （如 SAN ±1d3、HP ±1d3、Luck ±1d10），且默认不改核心属性。

本轮已定口径（2026-12-07）：

- **数值来源**：道具/事件效果一律用骰子表达式（`1d3`、`1d10`），
  由现有骰子层执行；LLM 只提议表达式，不选具体数值。
- **归属与可见性**：普通道具按获得者发放（相关玩家，默认不复制给全队），
  放个人背包、仅本人可见；不影响属性、用于推进事件的关键道具放公共背包。
- **永久性**：永久属性效果只允许硬核模式；非永久属性效果在冒险结束时回滚，
  不做多冒险次数上限；特质可 `adventures:N` / `until_event` / `permanent`。
- **特质**：只绑角色，可携带属性效果，属性与特质共存亡；
  `permanent` 且带属性仅硬核允许。
- **保底结局**：故事创建时必须含 `guaranteed` 结局；引导耗尽进入保底结局
  并触发回滚。
- **使用次数**：个人道具按双击使用扣次数；公共道具无上限；
  拖出背包丢弃需确认，确认后不可撤销。
- **不可挽回**：硬核死亡回滚全部属性、保留特质、清空背包、进墓地；
  非硬核坏档回滚到进入冒险时的快照。
- **迁移**：先登记接口与 schema，再做增量迁移；CoC 现行库只加新表，
  不破坏旧字段。

## 1. 与既有道具设计的对照

| 设计点 | 原设想（spec 20） | CoC 先行处理 | 可行性 | 顺序 |
| --- | --- | --- | --- | --- |
| `warehouse` 故事外仓库 | 账号级、永久、上限 100 | 暂不做 | 高成本，跨规则 | 3D |
| `backpack` 背包 | 账号级、永久、不绑角色 | 暂不做 | 高成本，跨规则 | 3D |
| `session_backpack` 局内背包 | 本局带入 + 获得，退出清空 | **做** | 中 | 3A/3B |
| `public_backpack` 公共背包 | 关键道具，随局生成/销毁 | **做** | 中 | 3A/3B |
| `persistent_item` 可带出道具 | 退出保留 | 暂不做 | 依赖账号容器 | 3D |
| `session_item` 当局限定道具 | 退出删除、效果回滚 | **做** | 中高（需账本） | 3A/3B |
| `key_item` 关键事件道具 | 无属性，只有名字 + 描述 | **做** | 低中 | 3A/3B |
| Item Agent 生成道具 | 故事 Agent 发布命令 | 后做；先确定性模板 | 中（成本/延迟） | 3C |
| 属性影响 1–10 随机 | 环境倾向决定属性，数值随机 | **改为 CoC 原生小步效果** | 中高风险 | 3B |
| 退出/死亡回滚 | 当局道具删除、效果回滚 | **做** | 中高（需账本） | 3A |
| 关键道具节点伴生 | 节点解决后发放 | **做** | 低 | 3A/3B |
| 多人每人一件/全队一件 | **全队一件** | 公共背包单实例、不复制；相关角色有使用权 | 中 | 3B 已定 |
| UI 双击使用 | 局内背包双击一次 | **做** | 中 | 3B |
| 可见性/泄密 | 关键道具不泄露节点/秘密 | **做** | 低 | 3A |

## 2. 现状与差距（2026-12-07 核实）

| 能力 | 现状 | 差距 |
| --- | --- | --- |
| 角色背包 | `inventory: list[str]`（角色卡字符串数组） | 没有实例、来源、次数、容器 |
| 生效字段 | `apply_effects` 支持 `hp / mp / san / luck` 的 `delta/set` | 不支持技能、属性、condition、生命周期、叠加 |
| 条件 | `combat.conditions: list` 已有字段但基本未用 | 没有来源、生命周期、移除规则 |
| 效果事件 | 只有 `state.changed`（field/before/after/reason） | 没有 `effect.proposed/applied/rejected` 账本 |
| 回滚 | 直接覆写 `room_character.state_json` | 没有正向/反向账本，退出回滚困难 |
| 关键节点 | `resolve_node` 写 `resolved_nodes`、`flags`、线索 | 没有节点伴生道具发放 |
| 工具 | CoC 白名单含 `coc_damage` / `coc_first_aid` 等 | 没有 `use_item` / `grant_item` / `propose_effect` |
| UI | 角色面板显示 `inventory` 字符串列表 | 没有背包格、使用、公共背包 |
| 账号容器 | 只有 `profile` / `character` | 没有 warehouse / account backpack |
| 多人归属 | 房间成员、`room_character` 已有 | 没有道具所有权与公共可见性规则 |

## 3. CoC 适配原则

1. **效果必须小而确定**：优先 `SAN/HP/MP/Luck` 的小步变化；
   技能/属性调整只做临时 modifier，不做永久大幅加成。
2. **condition 是 CoC 的“特质”**：临时疯狂、恐惧症、重伤、中毒、诅咒；
   必须有 `source`、`scope`（`adventures:N` / `until_event` / `permanent`）、
   `removable`、`stacking`；不按真实时间自然过期。
   **特质允许携带属性效果**，属性变化与特质共存亡：特质获得时应用，
   特质移除/到期时按账本回滚，不单独存在。
3. **关键道具只承载剧情**：无属性，只有名字、描述、可见性、消耗规则；
   使用效果由节点/flag/线索确定性驱动。
4. **所有效果走账本**：`effect.proposed → effect.applied/rejected`；
   退出/死亡按账本回滚，不靠快照猜测。
5. **LLM 不直接改状态**：道具使用与效果提议都是工具调用，由引擎裁决。
6. **数值由骰子层生成**：效果只声明骰子表达式（`1d3`、`1d10`），
   由 `DiceRng` / `roll_dice` 执行并记录结果；禁止 LLM 自选数值，
   禁止无表达的“随机 1–10”。
7. **归属按获得者**：普通道具只发给相关玩家，默认不复制给全队；
   放入个人背包，仅本人可见。
8. **公共背包只放事件道具**：不影响属性、用于推进事件的关键道具
   进公共背包；公共可见不等于公开叙事，仍受线索/发现状态约束；
   公共背包只有道具 Agent 可增删改，故事 Agent 通过工具调用它，
   玩家只有使用权。
9. **永久性分级**：`session`（退出回滚）→ `adventure`（当前冒险，结束回滚）
   → `permanent`（仅硬核，一次性或永久）；属性效果不做多冒险次数上限；
   特质可 `adventures:N` / `until_event` / `permanent`。
10. **使用次数只随双击使用变化**：个人道具有次数，公共道具无上限；
    拖出背包丢弃需确认，确认后不可撤销。
11. **死亡与不可挽回是引擎硬状态**：AI 只有建议权；硬核死亡回滚属性、
    保留特质、清空背包、进墓地；非硬核坏档由引擎自动回滚到冒险开始快照
    （非玩家存档）。

## 4. 可行性评估

| 维度 | 评估 | 说明 |
| --- | --- | --- |
| 数据模型 | 中 | 新增 `ItemInstance` / `ItemTemplate`；不改现有角色卡主结构 |
| 数据库迁移 | 中 | 3A 先登记接口，再做增量 Alembic；只加新表，旧 `inventory` 保留 |
| 效果引擎 | 中 | 扩展 `apply_effects` 到 skill/characteristic/condition；加白名单与叠加 |
| 效果账本 | 中高 | 需要 event + 反向应用；与 spec 21 共用契约 |
| 回滚 | 中高 | 依赖账本；退出房间/死亡/局内道具清理三类场景 |
| 节点伴生 | 低 | `resolve_node` 已有节点结果与 flags，挂发放钩子即可 |
| 工具接入 | 低中 | 新增 `use_item` / `grant_item`，CoC 白名单加两项 |
| UI | 中 | 局内背包、公共背包、使用/描述；不涉及 3D |
| Item Agent | 中 | schema、白名单、种子、fallback、成本控制 |
| 账号容器 | 高 | 新表、归属、转移、上限、跨规则；后置 |
| 多人归属 | 中 | 已定全队一件；相关角色可用，公共背包单实例 |
| 平衡 | 中高 | CoC 百分制敏感；数值必须走骰子层，永久效果只限硬核 |

## 5. 排序

### 3A：CoC 契约与确定性引擎（P0）

0. **接口登记（先于迁移）**：先把模型、事件 payload、工具 schema、API schema
   登记进现有契约；旧 `inventory` 字段保留。接口登记完成后再做数据库迁移，
   避免边写边改表。
1. **Effect 契约扩展**：在现有 `Effect(kind, target, value, meta)` 基础上支持
   `condition` / `skill` / `characteristic`，并定义白名单、上限、叠加与生命周期
   （`scope`）；`value` 支持骰子表达式，由 `DiceRng` 执行。
2. **效果账本**：新增 `effect.proposed` / `effect.applied` / `effect.rejected`；
   每次应用记录 `source_type`（node/item/check）、`source_id`、`before/after`、
   `idempotency_key`。
3. **最小道具模型**：`ItemTemplate` + `ItemInstance`，只支持
   `session_backpack` / `public_backpack` 两个容器；`key_item` 无效果字段。
4. **工具**：`use_item`（确定性使用）、`grant_item`（仅引擎/节点调用）；
   CoC 工具白名单加入这两项。
5. **节点钩子**：`resolve_node` 成功后按节点配置**调用道具 Agent**
   发放关键道具；关键道具使用写入 flag/线索，不直接改属性。
6. **回滚**：退出房间、冒险结束、硬核死亡、局内道具清理时，
   按账本反向应用效果。
7. **特质层**：统一 `Trait` schema；归一 `conditions` 字段位置；
   CoC 增加 condition/trait 工具并加入白名单；角色增加 `adventure_count`
   （绑定角色，不挂档案）；
   CoC 墓地按硬核开关（标准模式仍关闭）。
8. **测试**：契约断言（见第 7 节）。
9. **迁移时机**：3A 接口与测试通过后，执行增量 Alembic 迁移（只加
   `item_template` / `item_instance` / `effect_record` / `trait` 等新表与
   `adventure_count` 字段）；不在 3A 之前改现行 CoC 库，不做破坏性列变更。

### 3B：CoC 垂直切片（P1）

以 `core_coc7e / the_thirteenth_bell` 为样本，做一条完整链路：

- `key_item`：守夜人的钥匙 / 钟锤碎片（无属性，节点伴生，使用触发 flag/线索）；
- `session_item`：镇静剂（恢复 SAN 1d3，一次，退出回滚）；
- `condition/trait`：临时疯狂 / 恐惧症（SAN 单次损失 ≥5 时施加；
  `adventures:N` 或 `until_event`，带解除事件；也可以是永久无解）；
- `public_backpack`：关键道具全员可用，但不泄露未发现节点；
  只有道具 Agent 可增删改，玩家只有使用权；
- UI：局内背包 + 公共背包；双击使用，对话框上方提示“本次使用 xx 道具”；
  拖出背包弹丢弃确认；不可见道具不出现；
- 测评：发放、双击使用扣次数、丢弃不可撤销、公共道具无上限、
  回滚、可见性、无泄密、硬核死亡（不可回退）。

### 3C：Item Agent 与生成式道具（P2）

- 生成普通道具与关键道具；关键道具必须绑定节点/线索、无属性；
- 不生成账号级 `persistent_item`（留给 3D）；
- 输出结构化模板：名称、描述、类型、效果白名单/骰子表达式、次数、种子；
- 引擎校验：属性白名单、数值上限、叠加规则、关键道具绑定；
- schema 失败重试一次，再失败走确定性模板；
- 成本预算与缓存；默认关闭，按房间/规则开启。

### 3D：账号资产与跨规则（P3）

- `warehouse` / `backpack` / `persistent_item`；
- 账号级归属、转移矩阵、上限、删除；
- **2026-12-07 定案并实现：同一账号的不同档案/规则之间资产不互通**；
  仓库/背包按档案隔离，不做跨 CoC / DnD / 自定义的资产搬运；
- `warehouse_item.profile_id` + 迁移 `0021`；查询、带入/带出、删除、
  历史全部按 `profile_id` 过滤；`warehouse_event.profile_id` 记录审计；
- 旧数据迁移时归到该账号最早创建的档案，避免继续静默共享；
- 跨规则复用只作为思路沉淀，等当前玩法链路稳定后再做；
- 等 CoC 的 effect 契约与账本稳定后再做跨规则迁移，避免两套物品模型。

### 5.5 归属、可见性与生命周期（2026-12-07 修订）

#### 归属与可见性

| 道具类型 | 归属 | 容器 | 可见性 | 写入权限 |
| --- | --- | --- | --- | --- |
| 普通道具（奖励/事件引起、可有小效果） | 获得者 | 个人背包 | 仅本人 | 本人使用；引擎发放 |
| 关键事件道具（无属性、推进事件） | 房间 | 公共背包 | 相关角色可用（未发现节点除外） | **仅道具 Agent 可增删改** |
| DM 秘密道具 | DM | DM 层 | 仅 DM | 不在玩家上下文出现 |

- 多人关键道具默认**全队一件**：公共背包只保留一个实例，不做每人副本；
  相关角色拥有使用权，未发现/未参与对应节点的角色仍不可见。
- 个人背包不进入他人上下文，也不进入公共 RAG 召回。
- 公共背包可见不等于公开叙事：未发现节点的关键道具仍然不可见。
  **2026-12-07 已实现**：节点结算记录 `node_participants`；绑定
  `node_id` 的公共道具只对参与者可见、可用；无节点/旧数据保持全队可见。
- **公共背包只有道具 Agent 可以修改**（增、删、改、次数重置）；
  故事 Agent 通过工具调用道具 Agent，不直接写容器；
  所有玩家只有使用权，不能存入、取出、删除或改次数。
- **使用入口**：双击个人背包或公共背包中的道具，在对话框上方弹出
  “本次使用 xx 道具”；由服务端校验归属/可见性/次数后执行。

#### 使用次数与丢弃

- **个人道具**有 `uses_remaining`；**公共道具没有使用上限**
  （`uses_remaining = null`），因此不设置次数。
- 双击使用成功一次，`uses_remaining -= 1`；次数只与“实际使用”有关。
- 次数用尽：消耗品写 `item.consumed`；非消耗品保留但不可再用。
- **新建冒险时**，把道具从背包拖出会弹出“是否丢弃”；丢弃不可撤销，
  用户确认后删除道具并写 `item.discarded`。
- 使用次数是**背包层**属性，不受冒险次数限制；转移、丢弃、进入新冒险
  都不改变次数，只有双击使用才改变。

> 当前实现：`use_item` 已落地（校验归属/次数、应用效果、次数 -1、
> `item.used`/`item.consumed`）；房间结束/取消已按账本回滚 `item_use`
> 效果并把道具置为 `expired`；拖出丢弃、仓库/账号背包已落地。

#### 生命周期与永久性

| 作用域 | 含义 | 结束条件 | 回滚 |
| --- | --- | --- | --- |
| `adventure`（= 一局） | 当前房间 / 本次冒险有效 | 房间结束 | 按账本回滚 |
| `permanent` | 永久属性效果 | 仅硬核模式允许 | 一次性或无限，不自动回滚 |

- **一局算一次冒险**：`session` 与 `adventure` 同义，统一用 `adventure`；
  `adventure_count` 按角色累计，每完成一局 +1。
- **属性效果不做多冒险次数上限**：非永久属性效果统一在**当前冒险结束**时
  回滚，不使用 `max_adventures`。
- 例：道具使用 x 次，每次使本局某属性 +1d4；冒险结束全部回滚。
- **永久属性变化只允许硬核模式**：一次性生效或永久生效，不做“跨 N 次冒险”
  的中间态。
- **硬核模式也有冒险内效果**：受冒险范围约束的道具/事件在硬核同样存在，
  只是硬核额外允许永久属性变化。
- **特质只与角色绑定**：`owner_type = character`，不挂档案/账号；
  特质可以是 `adventures:N`（按冒险次数）、`until_event:<id>`（触发事件解除）
  或 `permanent`。永久特质允许无解除事件；无解就是真实永久，接受无解。
- **特质的属性效果与特质共存亡**：特质携带 `effects`，获得时应用；
  特质移除/到期时按账本整体回滚。不把特质效果拆成独立属性效果。
- **永久特质的属性效果受永久属性规则约束**：`permanent` 且携带属性的特质
  仅硬核允许；非硬核的永久特质只做叙事/条件，不带属性；
  非硬核要带属性，只能用 `adventures:N` 或 `until_event`。
- **特质叠加/冲突由规则集决定**：同一 `trait_id` 不重复；
  不同特质默认按属性加性叠加并 clamp；`stacking` 支持
  `stack / replace / ignore / max`；LLM 不参与裁决。
- **永久特质可见性**：永久特质写入权威角色状态；在角色面板与赛后档案的
  权威视图中显示（至少本人与 DM 可见）；无解时显式标注为永久。
  **2026-12-07 已实现**：特质卡片按永久/冒险次数/事件解除配色与图标区分，
  与普通状态分区；显示来源、剩余冒险次数、是否可解除、可见性。
- **特质由故事 Agent 处理**：引擎只记录与校验，不强行设计“解药”；
  故事 Agent 决定是否给出解除路径。
- **状态与时间无关**：不做按真实时间/回合自然过期的机制；
  结束条件只由状态自身属性（是否永久）和事件触发决定。
- **CoC 核心规则例外**：SAN/HP 等由规则本身决定的变化按 CoC 规则处理，
  但由道具/事件额外附加的属性修正仍受上述政策约束。

### 5.6 不可挽回、死亡与重玩（DiceFrame 对照）

DiceFrame 的做法是把“死亡 / 永久疯狂”做成引擎硬状态，而不是叙事描述：

- 死亡、永久疯狂、永久属性变化都由引擎写入存档；
- AI 只有建议权，不能通过叙事“赦免”或“逆转”；
- 玩家侧可以用时间线回溯/重玩。

本项目采用前两条，但**不做存档/回退**（第 6 条口径）：

| 场景 | 引擎行为 | 玩家选择 |
| --- | --- | --- |
| 硬核死亡 | 回滚全部属性变化；保留特质；清空背包；角色进墓地 | 接受结局，不可回退 |
| 永久疯狂 | 写入 `permanent_madness` 硬状态；普通恢复不可移除 | 接受，不可回退 |
| 非硬核不可挽回 | 引擎自动回滚到进入本次冒险时的快照 | 继续（无玩家存档/回退） |
| 普通死亡（非硬核） | 按规则处理，不产生永久属性残留 | 继续/重新开始 |

硬要求：

- 生命周期状态枚举：`alive / dead / permanent_madness / retired`；
- 事件：`character.died`、`character.madness_permanent`、`adventure.ended`；
  不做 `character.rewound`；
- **硬核模式已存在于建房选项**：直接使用 `room.difficulty == "hardcore"`，
  不新增独立开关；
- **CoC 墓地当前是全局关闭的**（`mode_config.py` 中 `graveyard: False`）：
  硬核房间需要按 `difficulty=hardcore` 打开墓地，标准/故事模式保持关闭；
- AI 不能写死亡/永久疯狂状态，只能调用引擎工具并接受裁决；
- “不可挽回”的判定条件必须显式，不能由模型自由解释；
- **不做玩家存档/回退**：非硬核的自动回滚是引擎行为，不是玩家可选操作。

### 5.7 特质层现状与缺口（2026-12-07 核实）

> 2026-12-07 已补齐统一特质层：`app/domain/traits.py` +
> `app/application/trait_service.py`；下表保留为当时的缺口清单，便于回溯。

此前**没有统一的特质层**，只有零散字段：

| 规则集 | 现状 | 缺口 |
| --- | --- | --- |
| DnD | `features: list[str]`（如“宿敌：兽人”）；`conditions: list[str]` + `dnd_condition` 工具 | features 只是字符串，无来源/生命周期/效果 |
| CoC | `combat.conditions: list[str]` 存在但基本未用；`mythos.sanity_effects: list` 未用；工具白名单没有 condition 工具 | 字段位置与通用 `_handle_condition` 写入的顶层 `conditions` 不一致 |
| 自定义 d100 | 无统一 traits/conditions 字段 | 需要新增 |
| 通用 | `_handle_condition` 写 `sheet["conditions"]` | CoC 实际读 `combat.conditions`，两边需要归一 |

3A/3B 必须补齐：

- 定义统一 `Trait`：`trait_id`、`name`、`source_type/source_id`、
  `owner_type = character` / `owner_id`、
  `scope`（`adventures:N` / `until_event:<id>` / `permanent`）、
  `effects?`、`visibility`、`removal_event?`（可空；永久特质允许无解）；
- 归一 conditions 字段位置；CoC 增加 condition/trait 工具并加入白名单；
- 角色增加 `adventure_count`（一局 +1，绑定角色，不挂档案）；
- 硬核房间（`difficulty=hardcore`）打开 CoC 墓地；标准/故事模式保持关闭。

### 5.8 道具 Agent 工具契约（2026-12-07 已定）

> 当前实现（2026-12-07）：`ItemAgentService` + `ItemInstance` +
> `item_agent_create` 工具 + `GET /rooms/{id}/items` 已落地；
> 已写个人/公共容器。使用、效果应用、退出回滚与 UI 仍待后续。

“对应 Agent”就是**道具 Agent**。故事 Agent 不直接写容器，而是调用工具化的
道具 Agent：

```text
item_agent.create(
  turn_id,
  source_type: "story_event" | "key_node" | "reward",
  source_id,
  item_type: "ordinary" | "key",
  target_container: "personal" | "public",
  recipient_profile_id?,   # ordinary 必填；key 可为空
  node_id?, clue_id?,      # key 必填其一
  seed,
  context
)
```

道具 Agent 的职责：

1. 生成结构化道具：`name`、`description`、`item_type`、
   `uses_remaining`（个人道具才有；公共道具为 `null`）、
   `effect_expr`（骰子表达式，可空）、`visibility`、`node/clue` 绑定；
2. **直接写入目标容器**：个人背包或公共背包；
3. 写入 `item.created` / `item.acquired` 事件；
4. 向故事 Agent 返回：

```text
{ item_id, name, item_type, container, recipient_profile_id?,
  uses_remaining?, effects?, visibility, event_seq }
```

权限边界：

- 道具 Agent **可以写道具容器**，但**不能写角色属性/技能/condition**，
  不能应用效果，不能推进节点；
- 效果只在玩家双击使用时由引擎裁决和应用；
- 关键道具必须绑定节点或线索，只能进公共背包，不能带属性；
- 故事 Agent 不直接写容器，只通过 `item_agent.create` 发起；
- 节点结算由引擎触发，但仍**调用道具 Agent** 写入关键道具，
  走同一套事件与可见性；
- 幂等：`turn_id + idempotency_key` 重复调用返回同一道具，不重复创建；
- **数值只允许骰子表达式**：`effect_expr` 为 `1d3` / `1d10` 等，
  不允许“随机数值”；种子随房间/回合记录，保证可复现。

#### 一致性审核（需要，先做确定性）

道具 Agent 生成关键道具/普通道具后，先过确定性审核，再写容器：

- schema 合法：必填字段、类型、长度；
- 关键道具必须绑定 `node_id` 或 `clue_id`，且 `effects` 为空；
- 可见性：不得包含节点 ID、秘密原文、结局摘要；
- 属性白名单、数值表达式合法、次数范围合法；
- 幂等/重复：同一 `idempotency_key` 不重复创建；
- 个人/公共容器与道具类型匹配。

语义一致性（是否与既有剧情矛盾）作为**可选**第二层审核，
按 DiceFrame 的“独立检定模型”方式处理：

- 使用与主叙事模型分离的 check/semantic review model；
- **复用已有模型配置，新增独立模型层（check tier）**：从已保存的
  OpenAI 兼容 provider 中选择 check model，不新建 provider 体系；
  用户可以在模型设置中切换 check model；
- 平台不内置默认模型；
- 配置字段：`check_enabled`、`check_provider_ref`、`check_model`；
  可选 `check_max_tokens`，但不设独立默认值，默认沿用整体请求预算；
- **必须显式配置 provider/model**；只填一半视为未配置，直接关闭；
  不能静默回退到主叙事模型或旧凭据；
- 只在高风险点触发：关键道具首次生成、永久特质/保底结局相关文案、
  检测到事实矛盾候选；
- 不做每回合全量审核；记录每次 token 与延迟；
  默认与主模型共享整体 generation/request budget，**不存在可配置的
  “主模型/审核模型预算比例”**；硬性成本控制靠选择更轻量的 `check_model`；
  每房间预算可作为本项目的可选护栏，不是 DiceFrame 的公开机制；
- 启用时审核失败阻断写入，返回故事 Agent 修正或重试；
  未配置或预算耗尽则只走确定性审核，不静默回退主模型。

#### 失败与重试

- 生成或写入失败时，道具 Agent **不写半成品**；
- 向故事 Agent 隐式返回 `{ ok: false, retryable: true, error }`；
- 同时写隐藏事件 `item.create_failed`（进 DM/诊断，不进入公共叙事）；
- 故事 Agent 收到后尝试重新生成；
- **重试上限为 1 次**：首次生成 → 确定性审核失败 → 重新生成一次 →
  仍失败则走内容包确定性模板；
- 没有可用模板时放弃本次生成，只保留隐藏失败事件；
- 重试过程不产生玩家可见消息，失败也不改变已有状态；
- 不做无限次 LLM 重试，避免成本与延迟失控。

#### 确定性模板覆盖范围

不设“所有道具都必须有模板”的全局白名单，按影响面分级。
这里的“确定性模板”指内容包 `items` 贡献里的效果定义（沿用内容包
`schema_version: 1`），不是独立的 schema 类型。DiceFrame 未公开
`items` 的效果字段 schema；本项目采用 `21_state_effects_ledger.md`
的 `{path, op, value | value_expr}` 约定：

| 道具类型 | 是否必须有确定性模板 | 说明 |
| --- | --- | --- |
| `key_item` | 必须 | 节点/线索绑定、无属性；模板定义名字与使用效果 |
| 普通道具（带属性/次数） | 必须 | 效果应用必须确定；名字/描述可生成 |
| 普通道具（纯叙事、无效果） | 不必须 | 只要求 schema 与可见性校验 |
| 账号级 `persistent_item` | 3D 再定 | 先不做 |

- 内容包决定具体清单，引擎只强制“有影响的道具必须有确定性效果”；
- 无模板且审核失败时，放弃生成，不写半成品。

#### 公共道具与公共叙事

- 公共道具创建成功后，公共叙事/系统消息使用道具 Agent 给出的名字：
  “已添加一个「xxx」道具”；
- 公共道具使用时进入公共叙事：“已使用「xxx」道具”，或由故事 Agent
  在公共叙事中描写；
- 隐藏关键道具不公告；未发现节点的道具不进入公共叙事；
- 名字与描述由道具 Agent 生成，**玩家不可自定义**。

#### 显示与结算顺序（2026-12-07 已定）

道具/特质对属性的影响，遵循 `21_state_effects_ledger.md` §5.6：

- **使用前**：只显示定义形式。骰子效果显示 `1d3`（可附 1–3），
  固定效果显示 `+5`，设置/上限显示 `设为 0 / 不超过上限`；
  不显示未来掷值；
- **使用后**：同时显示掷值与实际生效值，例如
  `掷出 3，SAN 已满，实际 +0`；
- **固定值效果**不伪装成骰子；未鉴定/隐藏道具不显示表达式；
- **属性表只存最终值**，表达式留在道具/特质定义与账本；
- **唯一真源**：`effect_expr`；描述文本不得手写另一个数值；
- **掷骰时机**：默认 `roll_on: use | trigger`；可选 `roll_on: create`
  用于创建时定值的道具，结果存 `ItemInstance`，使用前显示具体值；
- **顺序**：双击使用 → 校验归属/可见性/次数 → 骰子结算 → clamp/应用
  → 写属性表 → `effect.applied` → 叙事 → UI 显示结果。
- 个人/公共道具都遵守同一显示规则；公共道具的结果进入公共叙事，
  个人道具的结果只给本人（除非效果本身是公开的）。

#### 命名与描述风格

- 不设强制的硬 taxonomy；
- `style_guide` 是**可选文本**，不是强制 schema；可放内容包或系统提示；
- 引擎只做确定性检查：长度、禁用词、是否泄露、格式；
- 风格统一性依赖内容包质量与提示词，不靠引擎硬校验。

#### 当前实现（2026-12-07）

| 能力 | 位置 |
| --- | --- |
| `ItemInstance` 表 | `app/infrastructure/db/models.py`、迁移 `0016_item_instances` |
| 仓储 | `GameRepository.create_item/list_items/get_item/update_item` |
| 创建工具 | CoC `item_agent_create`：session → 个人，key → 公共 |
| 使用工具 | CoC `use_item`：校验归属/次数 → EffectService → 扣次数 |
| 使用接口 | `POST /rooms/{id}/items/{item_id}/use` |
| 结算回滚 | 房间结束/取消：回滚 `item_use` 效果、道具 `expired` |
| 节点伴生 | `resolve_node` 读取 `key_items`，调用道具 Agent 发公共关键道具；失败写 `item.create_failed` |
| 直接发放 | CoC `grant_item`：奖励/事件直接发放，不走生成模型 |
| 丢弃 | `POST /rooms/{id}/items/{item_id}/discard`：本人丢弃个人道具，不可撤销 |
| 玩家视角 | `GET /rooms/{id}/items?profile_id=`：自己的个人道具 + 公共道具；房主 `all_players=true` 看全队 |
| 前端背包 | 角色侧栏「背包」：公共/个人分组、双击使用、使用/丢弃按钮、次数与效果；房主可切换「全队」；支持拖拽丢弃 |
| 公共搜索 | 前端按名称/描述过滤公共背包 |
| 局外仓库 | `warehouse_item` 表 + `GET /me/warehouse?q=`；抽屉内按名称/描述搜索；双击/右键移入账号背包 |
| 账号背包 | 同表 `container=backpack`；`GET /me/backpack?q=`；双击/右键移入仓库 |
| 仓库转移 | 仓库/背包 → 房间个人背包；房间个人道具 → 账号背包；账号来源道具房间结束原样归还，消耗则从账号容器删除 |
| 删除与审计 | `DELETE /me/warehouse|backpack/{id}` 软删除；`warehouse_event` 记录 move/withdraw/deposit/return/delete；`GET /me/warehouse/history` |
| 容量 | 个人背包上限 **5**（对应首次演进文档的“带入最多 5”，`ITEM_PERSONAL_CAPACITY` 可配）；公共背包无上限；满时拒绝创建 |
| 事件 | `a2a.*`、`item.created/used/consumed/expired/discarded`、`effect.*`、`adventure.rollback_triggered` |
| 测试 | `tests/test_item_instances.py`、`tests/test_item_use.py`、`tests/test_item_settlement.py`、`tests/test_key_item_grant.py`、`tests/test_item_discard.py` |

未做：容量按规则集覆盖、转移历史分页/筛选。

交互口径：房间个人背包只有 5 格，不做搜索/排序；
账号仓库与账号背包用双击或右键互相转移，按钮保留作为无障碍替代。

### 5.9 保底结局与回滚（2026-12-07 已定）

故事 Agent 在创建故事结局时，必须至少设置一个**保底结局**
（`guaranteed: true`）：

- 保底结局是“无可挽回”的终点，保证故事一定能收束；
- **`guaranteed` 即 `irreversible`**：一旦进入并写入终局档案，
  就是不可逆状态，不把两者拆成可自由组合的标签；
- 可以有多个保底结局，但至少一个；
- 故事 Agent 应尽量引导玩家到达其他结局；
- 当引导/重规划耗尽、没有可达结局、或玩家明确走向不可挽回时，
  引擎进入保底结局，并触发回滚；
- 不允许无限引导或无限重规划。

“引导耗尽”由规则引擎判定，不是 AI 的耐心：

- 当前节点没有 eligible link；
- 前置条件全部不满足且无法补；
- 玩家持续偏离/重复失败达到**初始启发式阈值 10 次**
  （先做 10，后续用飞轮调整；主要判据仍是路径封闭/前置不满足；
  阈值是引擎配置，不写进规则包 schema）；
- 玩家明确拒绝继续；
- 触发后进入保底结局，不再继续劝说。

DiceFrame 没有“规则包级引导耗尽阈值”的概念，引导是运行时建议。
本项目的 10 次只是**引擎初始启发式**，不是平台规则默认，
后续由飞轮根据实际数据调整。

选择优先级：

```text
有条件命中的结局 → guaranteed 结局 → default 结局 → 最后一个结局
```

回滚：

| 模式 | 进入保底结局后的处理 |
| --- | --- |
| 硬核 | 按死亡/永久疯狂规则：回滚属性、保留特质、清空背包、进墓地 |
| 非硬核 | 引擎自动回滚到进入冒险时的快照 |

事件与审计：

- `ending.guaranteed_entered`；
- `adventure.rollback_triggered`（记录原因：引导耗尽/无路可走/玩家选择）；
- 回滚逐条引用 `effect_id`，可审计；
- 引导耗尽阈值与进入保底结局的条件必须显式，不能由模型自由解释。

### 5.10 骰子种子与不可变回执（2026-12-07 已定）

DiceFrame 的原则是“骰点先发生，结果再被叙述”，且由服务端结算。
本项目采用同样口径：

- **种子只来自服务端**，不接受客户端或叙事模型提供的种子；
- 种子组成：`room_id + turn_id + event_seq + ruleset_version +
  item/template_version + rng_version`；
- 记录到 `dice.rolled` / `effect.applied`：
  `seed_source`、`seed`（或可复现的 seed 摘要）、`rng_version`、
  `ruleset_version`、`template_version`、`expr`、实际掷值；
- **存储**：新增 append-only `dice_receipt`（或 v1 先写事件 payload）：
  `room_id`、`turn_id`、`event_seq`、`receipt_id`、`payload_json`、
  `payload_hash`、`character_fingerprint`、`world_fingerprint`、
  `complete_log_fingerprint`、`created_at`；只增不改不删；
- **哈希**：对规范化 JSON（键排序、UTF-8）做 SHA-256，
  覆盖 `{room_id, turn_id, event_seq, expr, rolls, total, seed, versions}`；
  `receipt_id = "sha256:<hex>"`；
- **源指纹分立三项**：`character_fingerprint`、`world_fingerprint`、
  `complete_log_fingerprint` 分别计算，不合并成单一指纹；
  任一不一致即拒绝过时的准备工作；
- `complete_log` 覆盖**完整战役日志**，不截窗口；
  增量/Merkle 是本项目可选的性能实现，不是 DiceFrame 的公开机制；
- 终局档案写入后不可修改；
- 回放使用记录中的掷值，不重新掷骰；
- 客户端只负责动画，不生成随机数、不改结果。

### 5.10 3B 实现：特质、条件与硬核生命周期（2026-12-07）

| 能力 | 位置 |
| --- | --- |
| 统一特质 schema | `app/domain/traits.py`：`trait_id/name/scope/effects/stacking/visibility` |
| 生命周期 | `permanent` / `adventures:N` / `until_event:<id>` |
| 特质服务 | `app/application/trait_service.py`：获取、叠加、移除、按事件/冒险过期 |
| 效果共存亡 | 特质效果走 `EffectService`，移除时按 `applied_effects` 整体回滚 |
| 工具 | CoC `trait_grant` / `trait_remove` / `trait_expire` / `coc_condition` |
| 条件归一 | CoC `conditions` 与 `combat.conditions` 合并到顶层 |
| 生命状态 | `coc_lifecycle`：死亡要求 HP=0，永久疯狂要求 SAN=0 或触发标记 |
| 冒险结算 | `app/application/adventure_settlement_service.py` |
| 硬核死亡 | 回滚属性到开局快照、保留特质、清空背包、角色进墓地 |
| 永久疯狂 | 角色状态写 `permanent_madness`，不能进入新冒险 |
| 冒险次数 | `character.adventure_count`，每完成一局 +1；迁移 `0020` |
| 墓地 | CoC 默认关闭；只有带 `dead` 标签的硬核死亡角色显示 |
| 面板 | 状态与特质分区；特质卡按 scope 配色/图标，显示来源、剩余次数、可否解除、可见性 |
| 公共道具可见性 | 节点参与者记录 + `public_item_visible`；非参与者不可见/可用 |
| 测试 | `tests/test_traits.py`、`tests/test_item_visibility.py` |

口径：

- 永久且携带属性的特质只允许 `difficulty=hardcore`；
- 同 `trait_id` 不重复，`stacking` 支持 `ignore/replace/stack/max`；
- 非硬核死亡回滚到开局快照，不写永久属性残留；
- 死亡/永久疯狂只能由引擎工具裁决，AI 叙事不能直接改写；
- 死亡/永久疯狂角色不能进入新冒险。

## 6. 走完这些链路能给平台带来什么

### 6.1 玩法层

- CoC 的调查循环从“读文本 + 掷骰”变成“资源 + 后果 + 选择”：
  镇静剂要不要现在用、钥匙带不带、临时疯狂要不要冒险继续；
- 关键道具让节点有实体感，玩家能“拿到、使用、失去”，而不是只听描述；
- condition 把 SAN 压力变成可操作的状态，而不是叙事里的形容词；
- 玩家的创造性行动有了结构化落点，次要节点不再只是文本。

### 6.2 架构层

- 强制落地“叙事 / 状态分离”：道具与效果成为引擎事实，模型只负责描写；
- 效果账本为回放、回滚、分支、世界线打基础，后续所有规则集复用；
- 让 `state_json` 从“直接覆写”走向“可追溯变更”，降低状态漂移；
- 与 spec 21 的裁决契约合并，避免 CoC、自定义各写一套。

### 6.3 内容与生产层

- 关键道具、局内道具、条件可以数据驱动，内容包可扩展；
- Item Agent 把“道具数值设计”从人工前置变成引擎校验后的生成，
  降低后续模组的生产成本；
- 道具/效果事件进入归档与回放，赛后回顾更完整。

### 6.4 评测与飞轮层

- 新增可测维度：道具获得率、使用率、消耗率、回滚成功率、
  节点伴生发放、关键道具泄露；
- 飞轮可以优化“道具生成质量”和“效果平衡”，而不是只优化文风；
- 黄金集可以加入“道具使用前后状态一致”“退出回滚一致”等硬断言。

### 6.5 产品层

- 与纯文本 AI 跑团拉开差距：有可操作的道具、有代价的状态、有后果的选择；
- 为后续账号资产（仓库/背包/可带出道具）留出自然路径；
- 赛后档案能展示“你这局用过什么、失去了什么”，增强留存与分享。

### 6.6 成本与风险

- 数据库迁移与 UI 工作量真实存在，不能低估；
- CoC 百分制对数值极敏感，随机 1–10 属性必须禁止或严格限制；
- Item Agent 有 token/延迟成本，先做确定性模板；
- 多人归属已定全队一件；公共背包单实例，相关角色有使用权；
- 回滚语义必须一次定死，否则退出/死亡会出现状态残留。

## 7. 测评断言

| 用例 | 期望 |
| --- | --- |
| 节点解决发放关键道具 | `item.acquired`；进入公共背包；未发现节点不发放 |
| 使用关键道具 | 写入 flag/线索；按配置消耗；不改属性 |
| 使用局内道具（镇静剂） | SAN 按 1d3 恢复；`effect.applied`；次数 -1 |
| 退出房间 | 局内道具删除；效果按账本回滚；公共背包销毁 |
| 使用个人道具 | `uses_remaining -1`；`effect.applied`；次数只随实际使用变化 |
| 使用公共道具 | 公共道具无次数上限；不写 `uses_remaining` |
| 双击/重试 | 幂等键生效；不重复扣次数、不重复应用 |
| 拖出丢弃 | 弹确认；确认后删除，写 `item.discarded`，不可撤销 |
| 公共背包写入 | 玩家不能增删改；只有道具 Agent 可写 |
| 效果越界 | clamp 或拒绝；写入 `effect.rejected` |
| 条件重复施加 | 按 stacking 规则；不产生重复 trait/condition |
| 非永久属性效果 | 冒险结束回滚；不使用多冒险次数上限 |
| 硬核永久属性 | 一次性或永久；仅硬核允许 |
| 硬核死亡 | 回滚全部属性；保留特质；清空背包；进墓地 |
| 永久疯狂 | 引擎硬状态；普通恢复不可移除；接受，不回退 |
| 非硬核不可挽回 | 回滚到进入冒险时的快照 |
| 玩家频道 | 不出现未发现关键道具、节点 ID、秘密 |
| 回放 | 实时状态 == 账本重放状态 |
| LLM 直接改状态 | 状态不变；无 `effect.applied`；可标记 |
| 道具效果数值 | 记录骰子表达式与实际掷值；无 LLM 自选数值 |
| 普通道具归属 | 只给相关玩家；个人背包仅本人可见 |
| 公共背包 | 仅无属性事件道具；未发现节点不泄露 |
| 特质携带属性 | 特质获得时应用；移除/到期时整体回滚 |
| 道具 Agent 审核失败 | 不写容器；隐式回报故事 Agent；最多重试 1 次，不产生半成品 |
| 语义审核未配置 | 不调用第二模型；不能静默回退主叙事模型 |
| 语义审核已配置 | 仅高风险点触发；记录 token/延迟；失败阻断写入 |
| 公共道具创建/使用 | 公共叙事显示“已添加/已使用「xxx」”；隐藏道具不公告 |
| 玩家自定义描述 | 不接受；名字与描述由道具 Agent 生成 |
| 无随机数值 | 只记录骰子表达式与掷值；不允许随机数生成 |
| 骰子回放 | 使用记录中的掷值，不重新掷骰；`receipt_id` 不可变 |
| 使用前显示 | 显示 `1d3` / `+5` / `设为 0` 等定义形式，不显示未来结果 |
| 使用后显示 | 显示掷值与实际生效值；clamp 时显示实际 +0 |
| 固定效果 | 显示 `+5`，不伪装成骰子 |
| 未鉴定/隐藏 | 不显示效果表达式；揭示后显示 |
| `roll_on: create` | 创建时定值，使用前显示具体值；默认不启用 |
| 保底结局 | 故事必须含 `guaranteed` 结局；`guaranteed` 即 irreversible；引导耗尽进入并回滚 |

## 8. 待决策与已定口径

### 8.1 已定（2026-12-07）

- **数值来源**：骰子表达式由骰子层执行，LLM 不选值。
- **归属**：普通道具按获得者发放；个人背包仅本人可见；
  无属性的事件道具进公共背包。
- **公共背包权限**：只有道具 Agent 可增删改（引擎也通过调用道具 Agent）；
  故事 Agent 通过工具调用；玩家只有使用权。
- **道具 Agent**：故事 Agent 调用工具化的道具 Agent；道具 Agent 生成普通或
  关键道具（关键道具必须节点/线索绑定、无属性），直接写公共背包或个人背包，
  并向故事 Agent 返回创建结果；不生成账号级 `persistent_item`。
- **使用次数**：个人道具按双击使用扣次数；公共道具无上限；
  拖出背包丢弃需确认，确认后不可撤销。
- **属性效果生命周期**：非永久效果在冒险结束统一回滚；
  不做多冒险次数上限；永久属性效果只限硬核，一次性或永久。
- **一局一次冒险**：`session` 与 `adventure` 同义；`adventure_count`
  绑定角色，每完成一局 +1。
- **特质生命周期**：只绑角色；`adventures:N` / `until_event:<id>` /
  `permanent`；永久特质允许无解，由故事 Agent 处理，接受真实永久。
- **特质携带属性**：特质获得时应用其 `effects`，移除/到期时整体回滚；
  属性变化与特质共存亡，不拆成独立效果。
- **永久特质带属性的限制**：`permanent` 且携带属性效果的特质仅硬核允许；
  非硬核的永久特质只做叙事/条件，不带属性；要带属性只能用
  `adventures:N` 或 `until_event`。
- **一致性审核**：先做确定性审核（schema、节点/线索绑定、关键道具无属性、
  可见性/泄密、白名单、幂等）；语义审核可选，使用独立 check model，
  必须显式配置（`check_enabled` / `check_provider_ref` / `check_model`；
  可选 `check_max_tokens`，不设独立默认）、不能静默回退主模型；
  只在高风险点触发，记录 token/延迟；无“预算比例”字段，
  成本控制靠选择更轻量的 check model 与整体 generation budget。
- **失败重试**：道具 Agent 失败不写半成品，隐式回报故事 Agent 重新生成；
  重试上限 1 次，仍失败走内容包确定性模板或放弃。
- **公共道具叙事**：创建/使用进入公共叙事，名字由道具 Agent 给出：
  “已添加一个「xxx」/已使用「xxx」”；隐藏道具不公告。
- **玩家自定义描述**：不允许；名字与描述由道具 Agent 生成。
- **数值**：只允许骰子表达式，不允许随机数值；种子随房间/回合记录。
- **保底结局**：故事创建时必须含 `guaranteed` 结局；可有多个但至少一个；
  `guaranteed` 即 `irreversible`；故事 Agent 优先引导其他结局；
  引导耗尽/无路可走进入保底结局并触发回滚。
- **引导耗尽条件**：无 eligible link、前置条件全不满足、持续偏离、
  玩家明确拒绝；固定次数初始启发式为 **10 次**，后续用飞轮调整，
  不写进规则包 schema。
- **骰子种子与回执**：种子只来自服务端；记录 seed 组成、rng/ruleset/template
  版本、掷值与 `receipt_id`；新增 append-only `dice_receipt`，
  SHA-256 规范化 JSON，记录 `payload_hash` 与分立的
  `character_fingerprint` / `world_fingerprint` / `complete_log_fingerprint`
  （完整日志，不截窗口）；终局档案不可变，回放不重掷。
- **特质叠加**：由规则集决定；同 trait 不重复，不同特质默认加性叠加并 clamp；
  `stacking` 支持 stack/replace/ignore/max。
- **永久特质可见**：写入权威状态，角色面板与赛后档案显示；无解时显式标注。
- **命名风格**：不设硬 taxonomy；`style_guide` 是可选文本（非强制 schema），
  可放内容包或系统提示；引擎只做长度/禁用词/泄露等确定性检查。
- **显示契约**：使用前显示定义形式（`1d3` / `+5` / `设为 0`），
  使用后显示掷值与实际生效值；属性表只存最终值；未鉴定/隐藏不显示表达式；
  `effect_expr` 唯一真源；默认 `roll_on: use | trigger`，
  可选 `roll_on: create`。
- **模板覆盖**：不设全局白名单；关键道具与带效果道具必须有确定性模板，
  纯叙事道具不强制；内容包决定清单，引擎强制效果确定性。
- **状态与时间无关**：结束条件由状态属性与事件触发决定，不按真实时间过期。
- **硬核死亡**：回滚全部属性；保留特质；清空背包；进墓地。
- **永久疯狂**：引擎硬状态；普通恢复不可移除；接受，不回退。
- **非硬核不可挽回**：引擎自动回滚到进入冒险时的快照；不做玩家存档/回退。
- **硬核入口**：沿用建房时已有的 `difficulty=hardcore`，不新增开关。
- **迁移**：先登记接口，再增量迁移；旧 `inventory` 保留。

### 8.2 仍需确定

- [ ] 语义审核的具体模型选型（DeepSeek / Ollama / 本地）；
  预算通过选择更轻量模型与整体 generation budget 控制，无独立比例字段；
- [ ] 飞轮跑起来后，10 次初始阈值的调整规则；
- [x] 永久特质呈现：分区、配色/图标、来源、剩余次数、可见性（2026-12-07）；
- [ ] 内容包 `items` 中本项目自定义效果字段的约定（沿用 schema_version 1）；
- [ ] 完整日志指纹的性能方案（增量/Merkle，不截窗口）。

## 9. 一句话总结

CoC 先行的价值不在于“多一个背包”，而在于用道具和条件把
“叙事自由、状态可信”落到真实玩法里：**道具可拿、可用、可失，
效果可查、可回滚、可评测**。账号资产与 Item Agent 都建立在这条链路之上。

## 10. 与总演进顺序的关系（2026-12-07）

总顺序写在 `04_roadmap_and_engineering.md` 第 7 节；本文档只负责其中的第 3 批。
合并后的顺序：

| 批次 | 内容 | 与 CoC 道具的关系 |
| --- | --- | --- |
| 0 | 契约冻结：状态裁决、记忆校验、引导叙事、前端事件 | 3A 依赖 0.1 的 Effect 契约 |
| 1 | 测试 + Agent 飞轮 | 本批不加内容 |
| 2 | 飞轮驱动引擎改进：RAG 分源/视角隔离、引导偏离、节奏 | 可与 3A 并行 |
| 3 | CoC 道具与效果：3A 契约引擎 → 3B 垂直切片 → 3C Item Agent → 3D 账号资产 | 本文档 |
| 4 | 表现层：3D 骰子/场景/过场 | 只依赖事件契约 |
| 5 | 按需：效果总线、账本派生、世界线、知识图谱、网格 VTT | 3C/3D 之后 |

依赖与红线：

- 3A 必须建立在第 0 批的 Effect 契约与事件账本之上；
- 3B 只做垂直切片，不扩内容；
- 3C 只在 3B 的断言通过后开启，且默认关闭；
- 3D 账号资产必须等 3A/3B 的回滚语义稳定；
- 第 3 批不应反向修改第 0 批契约。

最新口径对顺序的影响：

1. **骰子层数值**：3A 就接入现有 `DiceRng` / `roll_dice`，不新增随机数生成器；
2. **接口登记与迁移**：3A 第一步登记接口，契约测试通过后再做增量迁移；
3. **个人 / 公共背包**：3A 数据模型就分开，3B 分别实现 UI 与可见性；
4. **永久性**：3A 的 Effect 契约带 `scope`；属性效果不做多冒险上限，
   非永久效果在冒险结束回滚；`permanent` 等硬核验证后再开；
5. **使用次数与丢弃**：3A 加 `uses_remaining` 与 `item.discarded` 事件；
   3B 做双击使用、拖出丢弃确认与公共道具无上限；
6. **死亡/不可挽回与特质层**：3A 加 Trait schema（`owner_type=character`）、
   conditions 归一、CoC condition 工具、`adventure_count`、
   `difficulty=hardcore` 的墓地开关；3B 做硬核死亡、永久疯狂、
   特质生命周期断言；**不做存档/回退**；
7. **道具 Agent**：故事 Agent 调用 `item_agent.create`；道具 Agent 直接写
   个人/公共容器并回传创建结果。3A 登记工具与权限，3B 先用确定性模板，
   3C 再接生成式。
8. **特质携带属性**：3A 的 Trait schema 带 `effects`；特质移除/到期按
   `trait_id` 整体回滚；永久带属性仅硬核，3B 验证共存亡。
9. **一致性审核与失败重试**：3A 先做确定性审核；语义审核复用已有模型，
   新增可切换 check 层并显式配置（可选 `check_max_tokens`，
   默认共享整体请求预算）、不能静默回退；关键/带效果道具必须有
   确定性效果定义；失败隐式回报故事 Agent，3B 验证不写半成品与重试 1 次。
10. **公共道具叙事**：3B 公共叙事显示“已添加/已使用「xxx」”；
    名字由道具 Agent 给，玩家不可自定义；数值只走骰子。
11. **保底结局**：第 0 批 0.3 写入故事生成契约；3B 验证引导耗尽进入
    `guaranteed` 结局并触发回滚；`guaranteed` 即 irreversible。
12. **骰子回执**：3A 记录服务端 seed、rng/ruleset/template 版本、
    SHA-256 `payload_hash`、分立的角色/世界/完整日志指纹与 `receipt_id`；
    3B 验证回放不重掷、终局档案不可变。
13. **显示契约**：3A 定义 `effect_expr` 与显示格式；3B 验证使用前
    显示定义形式、使用后显示掷值与实际生效值、clamp 显示实际值、
    未鉴定/隐藏不显示表达式。
