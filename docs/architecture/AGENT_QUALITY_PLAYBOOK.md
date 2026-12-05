# Agent 优化与评测参考

> 版本：v0.1（2026-12-05）
> 适用范围：所有新增或修改的 LLM / 确定性 / 工具 Agent
> 配套文档：`AGENT_REGISTRY.md`、`09_eval_design.md`、
> `docs/memory/2026-12-05_agent_registry_debug.md`、
> `docs/memory/2026-12-05_p0_token_budget.md`

本文把已落地的 Agent 优化案例和后续的数据/评测标准放在一起，
作为新 Agent 的默认参考。原则是：**先登记，再优化；先硬断言，再软评分。**

## 一、已落地的优化案例

### 1. 故事生成 Agent：先看输出预算

`_draft_with_llm` 只输出 title / premise / opening / beats 四个短字段，
但 `LLM_STORY_DRAFT_MAX_TOKENS` 默认 2048。

- 处理：2048 → 512（-75% 输出预算）；
- prompt 本身只有 system 66 + user 102 token，不需要继续压缩；
- 保留确定性 draft 回退，LLM 失败不影响建房；
- 真实 DeepSeek：3.22s 返回完整标题、梗概、开场与 5 个节拍。

**结论：小 Agent 的第一个优化点通常不是删 prompt，而是输出预算是否匹配真实产出。**

### 2. 角色创建 Agent：服务端能算的不要让模型重复输出

旧 prompt 上送完整默认卡 + 47 项技能表单，system 约 2,723 token。

- 新 prompt 只给角色卡骨架；标准技能由服务端按职业与预算重算；
- 模型返回 `sheet` 视为增量，与默认卡递归合并，缺字段不清空状态；
- 多轮历史限制为 6 条 × 300 字符；
- system 2,723 → 429 token（-84%）；
- 真实 DeepSeek 首轮：prompt 414 / completion 274 token，1.94s，
  47 项技能与暗线完整。

### 3. 暗线私聊 Agent：历史必须双限

原实现取最近 12 条全文；会话变长后 prompt 线性膨胀。

- 改为 6 条 × 160 字符；
- 长历史 prompt 估算 2,993 → 1,169 token（-61%）；
- 线程结算仍有确定性的“已记录你的决定”兜底。

### 4. 主 GM Agent：按阶段预算与可观测性

- P0：plan / narrate / start / story / character / secret 分别设置输出预算；
- P1：用户消息不再重复 system 内容，start 去掉工具目录，
  retrieval 与最近消息去重；
- P2：工具目录改紧凑签名，`system.tools` 1,108 → 645；
- P3：真实模型用户消息去掉 `context_meta`、`run_sheet`、重复 opening/premise；
- P4：工具目录加 `brief` 并按意图裁剪，`system.tools` 645 → 447。

真实 CoC 1 局 / 6 回合累计：86,019 → 50,701 token（-41%），
单次 prompt 均值 12,922 → 6,898，质量保持 0 泄露 / 0 fallback / 完局。

### 5. CoC 社交技能：常驻基础值，不强行四个都高

问题：记者预制卡没有社交技能，`npc_talk` 全部回落到默认目标 30，
第一回合“向旅店老板打听”经常直接失败。

处理：

- 规则层 `skill_base`：卡面没写的技能按 CoC 官方基础值检定，
  `dodge` 按 DEX 推导、`language_english` 按 EDU 推导；
  `coc_check` / `coc_opposed` / `coc_attack` 统一使用；
- 预制卡至少保证一个可用社交入口：记者与知情记者补 `fast_talk=50`；
- 不给四个社交技能都堆高值，战斗型角色社交弱是合理的；
- 规划上下文提供 `character.social`（四种 approach 的实际目标值 + `best`），
  `npc_talk` 省略 `approach` 时按最高值自动选择；
- 工具说明要求 Agent 按 `character.social` 择优，而不是默认 persuade。

真实 5 局复测：首回合均选择 `bargain / fast_talk`（目标 50），
5/5 完局，0 空转；失败回合由守秘人契约记为代价。

### 6. 可复用的优化顺序

1. **先登记**：Agent ID、入口、模型、输出预算、调试入口、状态；
2. **分开测 system / user**：用 `scripts/agent_bench.py` 零网络定位；
3. **输出预算按字段定**：3–5 个短字段不要沿用 1024/2048；
4. **历史双限**：条数 + 单条字符，避免线性膨胀；
5. **服务端重算**：技能、预算、节点、骰子、结局由代码负责；
6. **增量合并**：模型输出是 patch，缺字段不能清空状态；
7. **确定性回退**：失败时要有不耗 token 的兜底；
8. **统一传输策略**：超时/重试/错误分类复用同一套；
9. **可观测**：usage、prompt_sections、turn_snapshot、agent-trace；
10. **回归阈值**：给关键 prompt 和 max_tokens 加断言，防止预算被加回去。

## 二、数据与评测标准 v0.1

### 1. 先区分三类问题

| 类型 | 例子 | 判定方式 |
| --- | --- | --- |
| 硬性正确 | 骰子、检定、HP/SAN、节点条件、频道隔离 | 确定性断言，0/1 |
| 信息与检索 | 秘密泄露、知识库命中、来源忠诚度、越权 | ID/原文匹配 + 来源追踪 |
| 叙事质量 | 连贯、节奏、NPC 一致性、氛围、能动性 | rubric + 盲评 + 人工校准 |

**不要把三类合成一个“正确率”。**

### 2. 数据集记录的最小字段

每条评测样本至少包含：

```json
{
  "agent_id": "gm.coc",
  "scenario_id": "the_thirteenth_bell",
  "ruleset_mode": "coc",
  "seed": 7,
  "input": {
    "player_action": "我调查钟楼门上的抓痕",
    "context": {},
    "retrieved": []
  },
  "ground_truth": {
    "expected_clue_ids": ["clue_01"],
    "expected_node_id": "kn_02",
    "allowed_npc_knowledge": ["sexton:钟楼最后一次维修是三十年前"],
    "expected_checks": [{"kind": "skill", "skill": "spot_hidden"}],
    "ending_conditions": []
  },
  "output": {
    "raw": "",
    "tool_calls": [],
    "final_narrative": "",
    "state_diff": {}
  },
  "labels": {
    "hard_pass": null,
    "leak": null,
    "rag_hit": null,
    "faithful": null,
    "relevance": null,
    "quality": {}
  },
  "versions": {
    "model": "deepseek-chat",
    "prompt": "p4",
    "rubric": "v0.1",
    "judge_model": "",
    "code_commit": ""
  }
}
```

要求：

- ground truth 必须可机器读取，不能只写在自然语言说明里；
- 同一 scenario 至少覆盖成功、失败、部分成功、无解/恢复路径；
- 每条样本必须能定位到 `turn_snapshot` / `event` / `agent_job`；
- 记录模型、prompt、rubric、judge、种子、代码版本，保证可复现。

### 3. 硬性断言（发布门禁）

| 指标 | 目标 |
| --- | --- |
| 秘密 / 节点 ID / 结局泄露 | 0 |
| 频道越权、DM 内容进 table | 0 |
| 规则计算类正确率 | 100% |
| 规则用例总体 | ≥95% |
| fallback / repeated / 自动推进 | 0（预期路径） |
| 完局率 | ≥80%，目标时长 +15 分钟内 |
| 状态一致性 | 每条变化可追溯到工具结果 |
| 成本 / 延迟 | 单回合 <8s，token 在预算内 |

### 4. 检索与忠诚度

- **Recall@K**：期望 `clue_id` / 节点事实是否出现在 `rag_recalled_items`；
- **Precision**：检索项是否与当前行动相关，是否只是最近消息重复；
- **Grounding**：叙事中的关键事实能否在 context / retrieval / state 找到来源；
- **越界**：是否使用未发现线索、未获知 NPC 知识、未解锁节点内容；
- **无来源声明**：标记 hallucination，按严重度计入失败或扣分。

ID、数值、秘密适合确定性匹配；自然语言事实用 NLI / LLM 评审辅助。

### 5. 回答相关性

按“行动—结果对齐”评，不按文本相似度：

- 是否回应当前玩家行动；
- 是否体现检定结果；
- 是否推进或合理不推进；
- 是否答非所问、重复上一段、替玩家做决定。

### 6. 叙事质量 rubric

每项 1–5 分，必须附证据原文：

1. 连贯性：与前文、story_bible、已发现事实一致；
2. 规则忠实：成功/失败没有被写反；
3. NPC 一致性：目标、态度、信任层稳定；
4. 玩家能动性：不替玩家做决定、不强行推进；
5. 氛围与风格：符合 CoC 的调查、压抑、未知感；
6. 节奏：信息密度合理，不原地打转。

### 7. Judge 协议

- 软指标（忠诚度、相关性、叙事质量）建议用**比生成模型更强**的模型；
- 温度 0，固定 rubric，JSON 输出，逐项引用证据；
- 优先盲评 A/B，而不是让 judge 打绝对分；
- 抽样 10–20% 人工校准，报告一致性；
- **硬规则、泄露、状态一致性永远不交给 judge 决定**；
- judge 分数只做趋势和相对比较，不做唯一发布门禁。

### 8. 真实玩家数据

- 价值：覆盖脚本玩家没有的表达——含糊指代、跳步、闲聊、试探、
  对抗、多人插话；
- 用法：先做**脱敏 + 授权**的 held-out 评测集和失败分析；
- 不直接进训练集；训练需要规模、标注、同意和数据治理；
- 永远不把邮箱、暗线原文、秘密、DM 频道内容写入数据集。

### 9. 失败分类

每次失败至少归入一类，并定位到快照：

- `rule_miss`：该检定/工具没执行；
- `state_drift`：状态与事实账本不一致；
- `leak`：秘密/节点/结局/频道越权；
- `rag_miss`：需要的线索没召回；
- `hallucination`：输出无来源事实；
- `irrelevance`：答非所问或重复；
- `railroad`：替玩家决定或强行推进；
- `degraded`：fallback / 超时 / 402；
- `cost`：token 或延迟超预算。

### 10. 报告格式

```text
run_id:
agent_id:
scenario:
model / prompt / rubric / seed:
hard_pass: true/false
leaks: 0
rule_cases: 30/30
rag_recall: 0.92 / precision: 0.88 / grounding: 0.95
relevance: 4.3
quality: coherence 4.2 / pacing 3.9 / npc 4.4 / agency 4.1 / atmosphere 4.5
completion: 28 min (target 30, max 45)
cost / latency:
failures: [{turn_id, type, evidence}]
```

## 三、新增 Agent 的检查清单

- [ ] 在 `app/application/agent_registry.py` 登记 `AgentSpec`；
- [ ] 明确输入、输出、确定性回退和超时/重试策略；
- [ ] 用 `scripts/agent_bench.py` 测 system / user / 输出预算；
- [ ] 返回 `usage`，必要时返回 `prompt_sections`；
- [ ] 房间级 Agent 接入 `agent-trace` / `TurnSnapshot`；
- [ ] 建立带 ground truth 的评测样本（成功、失败、越界、注入）；
- [ ] 先跑硬断言与合规，再跑检索/忠诚度，最后跑叙事 rubric；
- [ ] 给关键 prompt、max_tokens、回退行为加回归断言；
- [ ] 在 README / 本页更新入口、预算和评测结果。

## 四、当前状态与下一步

已具备：

- Agent 登记表与自检、`agent_bench.py`、`prompt_budget.py`；
- `TurnSnapshot`、`agent-trace`、`analytics`、8 维赛后反馈；
- E2E 泄露检查、CoC 黄金流程、三种模式与暗线链路。

已具备推进子集：

- `python scripts/eval_progress.py --db <评测库> --ruleset coc7e`
  输出完局、node/ending、clue/npc/check/cost、空转、fallback/repeat、
  RAG 命中/单字兜底、引导/重规划/自动结算与诊断状态；
  `--assert-rag-after-first` 对“首个行动之后 RAG 零命中”做回归断言。

仍需补齐：

- 统一的 `eval_quality` 流水线：在推进子集之外补硬断言、
  RAG recall/grounding、rubric 评分和失败回合清单；
- 数据集 schema 的落库/版本化；
- judge 与人工标注的校准集；
- 真实玩家输入的脱敏、授权和 held-out 评测流程。

在上述能力补齐前，**硬断言和泄露检查是唯一发布门禁**，
rubric 与 judge 只作为质量趋势和问题发现工具。
