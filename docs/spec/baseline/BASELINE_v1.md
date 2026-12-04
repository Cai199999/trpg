# trpg-agent 基线 v1.0

> **已被 `BASELINE_v1_1.md` 取代，保留为历史基线。**
>
> 冻结日期：2026-12-02  
> 状态：基线冻结，进入最小可玩 MVP  
> 适用范围：单人/小规模内测，单房间、文字、AI GM、30 分钟一局

## 0. 基线结论

本基线只固化“能跑通一局并查看对话”的最小 MVP。其余能力保留在规格中，但不进入本轮编码。

- 形态：房间制 AI 跑团，AI GM 主持，文字对话。
- 规则：自研 d100 内核，一个原创短模组。
- 数据：SQLite + SQLAlchemy，事件日志为准。
- 架构：API → 应用服务 → 领域/仓库接口 → 实现；Agent → 工具网关 → 领域服务。
- 不做：好友、私聊语音、公开匹配、房主 DM 双频道、墓地、档案上限、举报后台、MySQL/Java/Kafka、微调。

## 1. 最小 MVP 范围

### 做

- 单房间、1–4 人、AI GM。
- 一个 30 分钟原创模组：灯塔最后一夜。
- 玩家角色：预生成 1 张卡，或从 1 张模板开始；不做完整车卡 UI。
- 对话流：AI、玩家、系统、骰子卡。
- 角色侧栏：数值、故事、背包、技能。
- 区域地图：迷雾、城镇、事件、玩家位置。
- 工具：`roll_dice`、`check_skill`、`move_token`、`update_character`、`resolve_node`。
- 关键节点：3 个，隐藏、软连接、允许重排/跳过。
- 次要节点：AI 不确定时询问玩家，玩家决定后落隐藏事件。
- 事件日志：房间内 `seq`、频道、可见性、canon。
- 金标流程：B 站真实跑团结构抽取 + 一个脚本化黄金局。
- 基础评测：骰子/检定测试、黄金局测试、泄露探针占位。

### 不做

- 登录注册、好友、私聊、语音、举报、档案下载、墓地、公开大厅、匹配。
- 房主 DM 模式、双频道 UI、AI 补位投票。
- MySQL、Redis、MinIO、Java BFF、Kafka。
- 大模型微调。

## 2. 金标流程

参考 B 站真实跑团结构，只提取节奏，不复制剧情：

- 《冷杉下的低语》01：29:12，短局节奏参考。
- 《地精屠杀者小队》01：41:39，桌面对话与冲突节奏参考。
- 《乌鸦旅舍》01：43:16，悬疑调查节奏参考。
- 《陵墓》短本：66:06，长局对照。

黄金局目标：

```text
AI 开场给背景与现状 → 问下一步
→ 玩家问 NPC → NPC 按知识回答
→ 玩家声明行动 → 工具判定 → 叙事
→ 关键节点 1/2/3 依次或绕路解决
→ 收尾结局
```

节奏：0–5 开场，5–15 调查，15–25 冲突，25–30 收尾。关键节点 3 个，至少两条软连接。

## 3. 架构

```text
app/
  api/            FastAPI 路由、Pydantic 视图
  application/    用例编排、上下文组装
  domain/         枚举、视图、协议、错误
  infrastructure/
    db/           SQLAlchemy 模型、仓库、会话
    llm/          LLM 协议、Mock、OpenAI 兼容
  tools/          工具注册表、骰子、游戏工具
  content/        run sheet 与模组 JSON
  static/         原生 HTML/JS/CSS
```

原则：

- API 不直接 import SQLAlchemy 模型。
- 应用层不写 SQL；仓库封装查询。
- Agent 只通过工具改状态；地图、角色、节点都走工具。
- 事件日志是对话与回放的唯一源。
- LLM 默认 Mock，可切换 OpenAI 兼容（DeepSeek）。

## 4. 数据表（MVP 子集）

`user`、`room`、`room_member`、`character`、`room_character`、`event`、`scene`

- 不做 vote、archive、social、graveyard、feedback、report。
- 事件：`(room_id, seq)` 唯一，只追加。
- 房间状态：`run_sheet_json`、`state_json`、`last_event_seq`。

## 5. API

```text
POST /api/v1/demo/sessions        创建演示局
POST /api/v1/sessions/{id}/start  开局
POST /api/v1/sessions/{id}/actions 提交行动/聊天
GET  /api/v1/sessions/{id}        房间、角色、地图、对话
GET  /api/v1/sessions/{id}/events 调试事件（只读）
GET  /                             单页 UI
```

## 6. 验收

- [ ] 打开页面能创建并开始一局。
- [ ] AI 开场给背景并询问下一步。
- [ ] 玩家输入能触发 NPC 回答、检定、地图移动、节点推进。
- [ ] 对话流可见，角色侧栏和区域地图可见。
- [ ] 3 个关键节点可完成，能走到结局。
- [ ] 玩家消息里不出现节点 ID、秘密原文。
- [ ] `pytest` 通过：骰子、检定、黄金局、事件序号。
- [ ] 代码分层：API、应用、领域、基础设施、工具。
- [ ] `black .` 通过。

## 7. 变更控制

- v1.0 冻结后，新功能进入 v1.1，不直接改基线。
- 好友、语音、DM 模式、墓地、MySQL/Java 等全部后置。
- 每次扩展先更新基线文档，再改代码。

## 8. 工程化演进

- SQLite → MySQL：仓库与模型保持可移植。
- Python 单体 → Java BFF：账号模块独立，API 版本化。
- 事件表 → outbox → Kafka：有真实异步需求再上。
- Mock → 真实模型 → 路由/微调：先评测，后训练。
