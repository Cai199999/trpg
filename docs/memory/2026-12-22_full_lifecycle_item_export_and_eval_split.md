# 全流程道具/角色传承导出与测评中台拆分（2026-12-22）

## 1. 测评中台拆分

- 原 `评测子中台` 拆分为：
  - **故事测评中台**（`story_evaluation`）：完整故事 `.md` 的叙事质量评测、修改简报、自动改写复评；
  - **其他测评中台**（`other_evaluation`）：聚合非完整故事类 Agent 评测（AI 辅助 KP、KP 只读桌聊、角色 Agent、道具 Agent、A2A）。
- 数据子中台（`data`）保持独立，负责制品/评测血缘/脱敏经验/任务队列存储。
- 新 API：`GET /api/v1/quality-platform/other-evaluations`；中台控制台 `/quality-platform` 新增其他测评列表。
- 当前 feature 数据聚合：kp_assist=pass、kp_ooc=pass、character_agent=pass、item_agent=pass、a2a=no_artifact。

## 2. 道具与全流程导出

- 故事 `.md` 新增 `## 关键道具`：汇总 `key_nodes[].key_items` 与 `clues[].requires_item`，展示 ID、持有者、获取方式、来源节点与关联线索。
- 导出新增 `## 全流程记录`：
  1. 房间创建与基础信息；
  2. 角色创建/提交/保留与角色库跨局使用；
  3. 关键道具（故事设计）；
  4. 对局道具实例（容器、归属、状态、来源、节点/线索）；
  5. 跨故事道具流转（`deposit → move_to_warehouse → withdraw` 等仓库事件链）；
  6. 故事测评与改进链（关联房间的评测分数/问题/改写摘要 + 当前 active 经验与最近审核记录）；
  7. 关键事件时间线。
- 同时改进 NPC/节点/GM 真相渲染：去重字段与事实列表，避免 Python dict 外壳直接落入正文。

## 3. 完整实跑验收

全新注册档案（profile #250，CoC）：

| 阶段 | 结果 |
| --- | --- |
| 第一局房间 | #181《潮汐钟楼的回声》，真实模型分层生成并开始 |
| 角色 | 创建并装备「林潮生」，赛后 `retain-character` 保存为角色库 #25（origin=retained，tags=[retained]） |
| 道具 | 局内获得「潮汐表」#75 → 存入账号背包 #18 → 移至仓库 → 第一局结束 |
| 第一局导出/测评 | `docs/stories/flow_room1_潮汐钟楼的回声.md`；故事测评 #9：score=80，passed=false，10 条发现问题、7 条脱敏经验 |
| 主平台改进 | 将第一局测评脱敏经验落库并激活为 active 经验（评测注入上下文 16 → 20 条，fingerprint 1d7e72334620cb39 → 25e785bedb21c40f） |
| 第二局房间 | #182《停摆渡口的湿脚印》，真实模型分层生成并开始；自动带入角色库 #25「林潮生」；从仓库带入道具 #18「潮汐表」为局内 #76 |
| 第二局测评 | 故事测评 #10：score=82（+2），找出新的 3 条硬问题与 10 条 warning，供下一轮反馈 |
| 第二局导出 | `docs/stories/flow_room2_停摆渡口的湿脚印.md`，包含 `## 关键道具`、完整全流程记录、两局测评与经验改进链 |

- 说明：第二局生成时 active 经验上下文默认上限为 20；随后已把默认上限提升到 50，确保全部 active 经验进入提示词。
- 验收 JSON：`data/golden/eval/full_lifecycle_acceptance_20261222.json`
