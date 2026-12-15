# 2026-12-15 演进计划 v2 实施与验证记录

## 基线

- 分支：`feat/coc-3a-item-container`
- 全量测试：`696 passed`（测试环境默认关闭外部 embedding 网络调用）
- 架构层检查：11 层 / 114 模块 / 未归属 0，PASS
- 服务：Portal `http://127.0.0.1:8900`

## 已实施条目

- Phase A1：`clue_12` 第二来源、`san_triggers`、终局 `choice_narrative`、`pacing` 世界时钟、暗线每节点限制与默认结算提示。
- Phase A2：实时物品/线索/属性约束（`party_inventory`、`npcs[].items`、`requires_item`）。
- Phase A3 / NG-1~4：`voice` 口吻锚点、`scene_keyframe`、`knowledge_ledger`、`foreshadowing_ledger`。
- Phase B1：SSE 流式行动 `POST /rooms/{id}/actions/stream`、前端流式预览与回退、`first_token_ms` 及阶段耗时、模型分级配置。
- Phase B2：分类检索与配额、四层记忆元数据、`LocalHashingVectorRetriever`、跨局 `SessionArchive` 冷档案。
- Phase B3：严格回合轮转 `turn_order`/`turn_member_id`（`NOT_YOUR_TURN`）、前端防抖队列、OOC 标记与隔离。
- Phase B4 / NG-5：单次修订闭环、规则/语义复核、并行后果审计与候选行动生成、ActionOptionAgent 后台候选预热缓存（TTL + 容量上限 + mock 跳过）。
- Phase C：关键词世界书、生成式场景卡、`style_guide`、可选第一人称视角中间稿、房间检查点创建/列表/恢复、人类 GM 每回合审批 API、正文 Swipe 变体 API + 前端按钮、四名预设角色 `solo_hook` 单人暗线钩子。

## 真实模型验证（deepseek-flash）

- 开局与角色知识边界：档案员/医生/仆人/侦探开局不提前知道旧案、仪式、附身。
- 确定性物品：玛拉明确表示没有钥匙串，钥匙由维尔太太保管。
- 线索可见性：残页由卢卡斯个人持有，`share_item` 公开后才可被其他玩家发现 `clue_08`。
- 流式与回退：SSE 返回 `text/event-stream`；模型偶发忽略 JSON 约束时自动回退普通响应链，仍输出正常叙事。
- 关键结论：钟声时机结论可由 `clue_08` + `clue_09` 形成并解锁结局。
- 维尔太太倾向校准（2026-12-15）：调整为失去弟弟后不愿提及旧主人/二十年前/艾德蒙；表现方式为回避、沉默、痛楚或借故转移话题，不直接说“别问了”。真实模型复测被轻声询问二十年前时回应“这宅子里的旧物，年头久了总有些声响”，随即借拨炉火和交代“夜里门窗要落闩”转开话题，未展开旧事或弟弟细节。

## 待人工/后续

- 人工盲评打分补齐（room3/room5/ending_cut 等，按用户要求跳过）；
- 完整真实模型多轮长局（含 4 人、终局分支）验收记录；
- 真实 embedding 服务接入实测（2026-12-15）：配置 SiliconFlow `https://api.siliconflow.cn/v1` + `BAAI/bge-m3`（1024 维），接口返回 HTTP 200；应用内 `RetrievalService` 正确选用 `OpenAIEmbeddingVectorRetriever`；语义查询「谁在敲门」对事件「走廊里传来一声清楚的脚步声响」命中 `source=vector`，score≈0.65，`sources={"vector":1}`。本地哈希回退与 HTTP 桩测试同时保留。
- 盲评人工评分与完整真实模型多轮长局验收记录（人工项按用户要求跳过）。
