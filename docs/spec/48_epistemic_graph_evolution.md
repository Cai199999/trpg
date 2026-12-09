# 认知图演进：三线索、推理链与普通故事迁移

> 状态：第一版已实现（2026-12-09）。  
> 来源：`47_coc_experience_target.md`、当前《黑鸦堡的雨夜》侦探故事、已有节点/多拍/分头/暗骰/AI 同伴能力。  
> 原则：引擎只提供通用机制；具体人物、线索、结论、结局全部放在内容数据中，**不写死任何侦探故事分支**。

## 1. 为什么需要「认知图」

当前故事图回答的是：

> 玩家从哪个节点走到哪个节点。

目标文档要求回答的是：

> 玩家知道了什么、凭什么知道、什么时候可以下结论。

因此需要一层独立于场景图的**认知图（Epistemic Graph）**：

```text
事实 / 场景
  → 线索（可发现、可遗漏、可分核心/奖励）
  → 结论（需要多条独立线索支撑）
  → 选择 / 路径 / 结局
```

场景图负责“去哪里”，认知图负责“想明白什么”。

## 2. 通用数据模型

### 2.1 线索 clue

```json
{
  "id": "clue_boot",
  "text": "地窖靴印与威廉鞋底吻合",
  "node_id": "kn_03",
  "tier": "core",
  "source_group": "physical",
  "conclusion_ids": ["concl_william_source"],
  "keywords": ["靴印", "鞋底", "地窖"],
  "visibility": "table"
}
```

字段说明：

- `tier`：
  - `core`：主线必须可获取；
  - `reward`：补全动机、背景、彩蛋，不影响主线；
- `source_group`：独立来源类别，例如 `physical / testimony / document / observation / ritual`；
- `conclusion_ids`：该线索可以支撑哪些结论；
- `visibility`：table / player / scene，沿用现有可见性。

### 2.2 结论 conclusion

```json
{
  "id": "concl_william_source",
  "text": "威廉夜里被艾德蒙的灵驱使，异象大多由他造成",
  "core": true,
  "min_evidence": 2,
  "evidence_pool": ["clue_boot", "clue_mirror", "clue_recording", "clue_mara"],
  "independent_groups": 2,
  "unlocks": {
    "links": ["kn_05"],
    "flags": ["knows_william_source"],
    "endings": ["ending_seal", "ending_wake"]
  },
  "hint": "还缺一个能独立证明这件事的来源"
}
```

规则：

- `core=true` 的结论必须在内容里至少配置 3 条线索、3 个独立来源；
- `min_evidence=2`：三线索是设计冗余，玩家拿到任意 2 条独立线索即可推出；
- `independent_groups`：证据必须来自不同来源组，避免“同一种说法重复三次”；
- `unlocks`：结论只用于解锁选项/路径/结局，不作为唯一通关门槛。

### 2.3 节点 node

```json
{
  "id": "kn_03",
  "clue_pool": ["clue_boot", "clue_diary"],
  "conclusion_hints": ["concl_william_source"],
  "beats_required": 3
}
```

- 节点不再自动发全部线索；
- 每个节点提供线索池，玩家通过调查逐条发现；
- `beats_required` 控制一个场景需要多少次有效调查。

### 2.4 玩家状态

```json
{
  "known_clues": ["clue_boot", "clue_mirror"],
  "conclusions": {
    "concl_william_source": {
      "status": "inferred",
      "evidence": ["clue_boot", "clue_mirror"],
      "reasoning": "玩家原话",
      "at": "..."
    }
  }
}
```

## 3. 引擎机制（通用，不含故事分支）

### 3.1 发现线索

新增工具：

```text
discover_clue(clue_id, node_id, source)
```

- 校验线索存在、属于当前/已解锁节点、玩家可见；
- 每个节点每拍最多发现 1 条线索；
- 成功后写入 `known_clues` 并发布线索事件；
- 核心线索兜底：
  - 节点结算时，如果该节点的核心线索一条都没发现，自动补发 1 条；
  - 奖励线索没有兜底。

### 3.2 形成结论

新增工具：

```text
form_conclusion(conclusion_id, evidence_clue_ids, reasoning)
```

校验：

1. 结论存在且未形成；
2. 证据线索都已在 `known_clues`；
3. 证据数 ≥ `min_evidence`；
4. 证据至少覆盖 `independent_groups` 个不同来源组；
5. 证据与结论的 `evidence_pool` 匹配。

结果：

- 通过：写入 `conclusions`，解锁 `unlocks`；
- 不通过：返回缺几条、缺什么来源类型，但不告诉答案。

### 3.3 结论与场景图

- 节点链接可增加条件：`conclusion:<id>`；
- 结局条件可增加：`conclusion:<id>`；
- 未形成核心结论时，仍允许推进到“失败/代价/逃离”类结局；
- 结论不是“唯一钥匙”，而是“解锁更好结局/更多选择”。

### 3.4 引导

- 卡关提示优先说“缺哪类来源”，不直接给结论；
- 已有 2 条线索时提示“还差一个独立来源”；
- 奖励线索不进入主线提示；
- 提示仍受时间/轮次阈值控制。

### 3.5 叙事约束

- 故事 Agent 不得在玩家未推理前直接说出结论；
- 只有玩家明确表达推理时，才调用 `form_conclusion`；
- 调查行动优先调用 `discover_clue`；
- 结论形成后，叙事才可以使用结论文本；
- `narration_guard` 增加结论泄露检查。

## 4. 以《黑鸦堡的雨夜》为设计样本

> 以下只是内容数据设计，不是引擎硬编码；换一个故事时替换数据即可。

### 4.1 核心结论

**结论 A：威廉是异象的源头**

- `core=true`
- 线索池：
  - 湿脚印（physical）
  - 镜中慢半拍的倒影（observation）
  - 地窖靴印吻合（physical）
  - 录音带里的两个声音（document）
  - 玛拉夜里看见威廉走向塔楼（testimony）
- 设计上至少 3 个独立来源；玩家拿 2 条即可推出。

**结论 B：维尔太太知道真相并故意放行**

- 线索池：
  - 塔楼门锁坏了却一直没修（environment）
  - 旧日记里的仪式页（document）
  - 维尔太太回避旧主人话题（testimony）
  - 玛拉看见她打开塔楼门（testimony）
  - 钟腹里未刻完的名字（physical）
- 至少 3 个独立来源。

**结论 C：仪式需要把名字还给钟**

- 线索池：
  - 录音里的“把名字还给我”（document）
  - 钟楼墙上的名字（physical）
  - 日记的仪式记录（document）
  - 维尔太太提到“旧主人不喜欢别人念他的名字”（testimony）
- 用于解锁封印/唤醒类结局。

**奖励结论**

- 艾达修改过睡眠记录（reward）
- 卢卡斯撕走了日记一页（reward）
- 维尔太太与艾德蒙的亲属关系（reward）

### 4.2 结局与结论

| 结局 | 条件 |
| --- | --- |
| `ending_seal` | 结论 A + C，成功封印 |
| `ending_wake` | 结论 A + B，唤醒威廉 |
| `ending_escape` | 任意，选择离开 |
| `ending_cost` | 部分结论 + 成功但付出代价 |
| `ending_lost` | 未形成核心结论或失败，保底结局 |

### 4.3 场景扩展

在现有 5 个节点基础上扩展：

- 门厅：脚印 + 邀请信 + 维尔太太口供；
- 镜厅：倒影 + 镜框号码 + 旧报纸；
- 地窖：靴印 + 日记 + 第二双靴子；
- 塔楼卧室：录音带 + 睡眠记录 + 艾达药箱；
- 钟楼：名字 + 钟腹 + 仪式痕迹；
- 新增可选场景：
  - 仆人房：玛拉口供；
  - 档案室：卢卡斯档案；
  - 礼拜堂：仪式背景。

每个节点 2–3 拍；核心线索至少一条在必经路径。

### 4.4 时间压力

- 剧情时钟推进到午夜时，仪式自动完成；
- 每次失败/拖延推进时钟；
- 钟声事件按时间触发，而不是等玩家点节点；
- 玩家必须在“继续查”与“阻止仪式”之间做取舍。

## 5. 迁移到普通生成式故事

生成式故事不能只生成“节点图”，还要生成“认知图”。

### 5.1 生成流程

```text
标签/冒险设想
  → LLM draft：标题/梗概/开场/节拍/候选真相
  → 引擎规范化：
       - 2–3 个核心结论
       - 每个结论 3 条线索
       - 线索来源组：physical / testimony / document / observation
       - 核心/奖励分层
  → 生成场景节点与线索池
  → 校验三线索与可达性
  → 失败回退到模板认知图
```

### 5.2 通用结论模板

不绑定具体故事，只绑定“故事结构”：

- 结论 1：**真凶/源头是谁**
- 结论 2：**谁在隐瞒/协助**
- 结论 3：**仪式/机制如何运作**
- 奖励结论：动机、往事、私人关系

### 5.3 通用来源组

生成时强制覆盖多个来源类别：

- physical：现场痕迹、物品、尸体、道具
- testimony：NPC 口供、同伴证词、日记
- document：档案、信件、录音、照片
- observation：玩家亲眼观察、暗骰、环境细节

同一结论的 3 条线索不得全部来自同一来源组。

### 5.4 生成校验

- 每个 core 结论 ≥3 条线索；
- 至少 3 个独立来源组；
- 至少 1 条核心线索在必经路径；
- 结局条件只引用存在的结论；
- 校验失败时自动补模板线索，而不是让故事无法通关。

### 5.5 兼容旧故事

- `conclusions` / `clue_pool` / `tier` 均为可选字段；
- 旧模组没有认知图时，回退到现有节点图；
- 新生成故事默认启用认知图；
- 未来内容包 schema 版本升级时再强制。

## 6. 验收与指标

### 6.1 单元测试

- core 结论线索数 ≥3；
- 独立来源组 ≥3；
- 证据不足拒绝结论；
- 同来源重复证据不计入；
- 核心线索兜底；
- 奖励线索缺失不影响主线。

### 6.2 集成测试

- 预设局：2 条独立线索 → 形成结论 → 解锁终局；
- 缺少结论 → 只能进入失败/代价/逃离结局；
- 提示不直接说出结论。

### 6.3 真实模型验收

- 完整跑一局；
- 记录：
  - 核心线索获取率；
  - 结论形成率；
  - 推理命中率；
  - 结局分布；
  - 是否出现“模型替玩家下结论”。

### 6.4 飞轮指标

- `core_clue_acquisition_rate`
- `conclusion_formation_rate`
- `evidence_independence_rate`
- `ending_distribution`
- `reasoning_hit_rate`
- `deadlock_rate`

## 7. 实施阶段

1. 数据模型 + 校验 + 旧数据兼容；
2. `discover_clue` + 核心线索兜底；
3. `form_conclusion` + 链接/结局条件；
4. 预设故事内容改造；
5. 生成式故事认知图生成；
6. 提示与叙事约束；
7. 真实模型飞轮与指标。

## 8. 明确不做

- 不在引擎里写死“威廉/维尔太太/钟楼”等故事分支；
- 不用固定文案替代玩家推理；
- 不强制所有结论都必须形成才能通关；
- 不把三线索变成“必须找齐 3 条”的硬门槛；
- 不让 AI 提议替玩家形成结论。


## 9. 第一版实现记录（2026-12-09）

### 已实现

- run_sheet 可选字段：
  - `conclusions`；
  - clue 的 `tier / source_group / conclusion_ids`；
- 工具：
  - `discover_clue`；
  - `form_conclusion`；
- 状态：
  - `known_clues` 复用 `state.clues`；
  - `state.conclusions`；
  - `unlocks.flags` 写入 `state.flags`；
- 核心线索：
  - 节点结算自动发放 core 线索；
  - 多拍节点每拍最多揭示 1 条 core 线索；
  - reward 线索不自动发放；
- 结局：
  - `condition_matches` 支持 `conclusion:<id>`；
  - 预设封印/唤醒结局需要对应结论 flag；
- 内容：
  - 《黑鸦堡的雨夜》增加 3 个结论、7 条线索、世界事件；
  - 生成式故事增加 1–2 个结论、每条 3 条线索、世界事件；
- 世界进程：
  - `WorldClockWorker` 独立按真实时间推进 `world_clock_min`；
  - 触发 run_sheet `world_events`，不依赖玩家行动；
- 提示：
  - 当前节点暴露 `clue_ids`，避免模型编造线索 id；
  - Prompt 要求调查用 discover_clue、玩家明确推理才用 form_conclusion。

### 真实模型验收

- 4 次调查行动后获得：
  - `clue_01`（physical）
  - `clue_03`（physical）
  - `clue_06`（testimony）
- 玩家提交推理后：
  - `concl_william_source` 形成；
  - `knows_william_source` flag 写入；
- 没有形成结论时，叙事只提示证据不足，不确认真相。

### 已发现的问题与修复

- 模型曾编造 `hall_wet_footprints` 等线索 id；
  - 修复：`world.current_node.clue_ids` 只暴露真实 id；
- 只靠节点结算发线索会导致玩家长期拿不到第二条线索；
  - 修复：多拍节点每拍揭示 1 条 core 线索；
- 玩家走了地窖路线、错过镜厅时，三线索冗余仍然成立：
  - `clue_01` physical + `clue_06` testimony 可以形成结论。

## 10. 阶段 7：飞轮指标（2026-12-09）

已实现：

- `core_clue_acquisition_rate`
- `conclusion_formation_rate`
- `evidence_independence_rate`
- `reasoning_hit_rate`
- `ending_distribution`
- `deadlock_rate`

数据来源：

- `state.clues` 与 run_sheet 的 core 线索；
- `state.conclusions` 与证据来源组；
- `conclusion.formed` / `conclusion.rejected` 事件；
- `state.ending_id`。

报告已写入飞轮 Markdown；`scripts/rag_window_compare.py` 可直接比较不同 RAG 窗口。
