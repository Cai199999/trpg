# 全平台层次化与可检测性治理（2026-12-05）

## 目标

把“每次改动先对齐层次、再补可量化检测、最后到统一入口检查”固化成机制，
而不是依赖记忆：

1. 全平台完整链路简图，每次更新同步；
2. 新功能先检索现有层：有则并入，没有才新建层；
3. 每个新调整必须配可量化链路信号；
4. 一个集成检查入口看当前水平；
5. 每次修改都能看到“改了哪些层、是否同步、指标是否通过”。

## 单一真源与生成物

| 文件 | 作用 |
| --- | --- |
| `app/application/platform_layers.py` | 层注册表真源：职责、模块、入口、依赖、信号、测试、缺口 |
| `docs/architecture/PLATFORM_LAYERS.md` | 自动生成的全链路 Mermaid 简图 + 层职责 + 每层信号 |
| `docs/architecture/layers.json` | 自动生成的机器可读注册表 |
| `docs/architecture/LAYERS_STATUS.md` | 自动生成的量化状态页（含已知缺口） |
| `scripts/layers.py` | check / render / find / changed / status |
| `tests/test_layers.py` | 模块归属、层完整性、简图同步的强制校验 |

## 11 个层

| 层 | 名称 | 主要职责 |
| --- | --- | --- |
| L1 | 入口、接口与账号 | Portal、Auth、Profile、HTTP/WS 契约 |
| L2 | 大厅、房间与席位 | 匹配、建房、加入、角色库/快照、状态机 |
| L3 | 规则、检定与角色卡 | CoC/DnD/自定义、骰子、四态、技能 |
| L4 | 故事准备与内容包 | draft/final、标签、内容加载、节点实例化 |
| L5 | 对局编排、Agent 与工具 | start/act、上下文、LLM、工具网关、暗线 |
| L6 | 节点路由与结局 | links/conditions、flags/clues、结局、语义可达性 |
| L7 | 意图、引导与重规划 | 规则意图、五级引导、耗尽信号、恢复边 |
| L8 | 观测、诊断与评测 | 事件、埋点、反馈、快照、诊断、E2E |
| L9 | 持久化、迁移与运行时 | 模型/仓储/事务、Alembic、配置、启动 |
| L10 | 客户端呈现与交互 | HTML/JS/CSS、地图、骰子、客户端计时 |
| L11 | 质量、治理与可检测性 | 层注册表、覆盖校验、状态页、pytest/E2E |

## 工作流（每次修改）

```bash
python scripts/layers.py find <关键词>   # 1. 先检索层
python scripts/layers.py changed         # 2. 改完看落在哪些层
python scripts/layers.py render          # 3. 同步简图与 JSON
python scripts/layers.py check           # 4. 模块归属/层完整性/同步
python scripts/layers.py status --write --tests  # 5. 量化状态
pytest -q                                # 6. 全量回归
```

新增模块但没归属任何层 → `pytest` 失败；
新增层但没信号/测试/简图同步 → `pytest` 失败。

## 集成检查入口

- CLI：`python scripts/layers.py status --write --tests`
- API：`GET /api/v1/platform/layers`（模式服务）
- 本地启动：`scripts/dev_up.py` 每次打印 `层自检：PASS/FAIL`
- 页面：`docs/architecture/PLATFORM_LAYERS.md`（简图）、
  `docs/architecture/LAYERS_STATUS.md`（状态）

## 首次自检结果（2026-12-05）

### 层次化

- 层数：11；主链路边：14。
- app 模块：76 个；已归属 76 个；未归属 0。
- 注册表校验：PASS（层 id、依赖、信号、测试路径、简图同步均通过）。
- 已知结构债：
  - L5 `GameService` 仍同时承担编排、引导触发、结算与快照写入，
    后续可按 L5/L6/L7 边界继续拆分；
  - L10 只有资源存在性信号，缺 Playwright 自动化 UI 回归。

### 可检测性

- 信号：33 项，覆盖全部 11 层；每层至少 1 个可量化信号。
- 首次状态：31 项通过、0 警告、2 项 n/a
  （结局阻塞比例、未分类意图比例；原因是现有库没有新格式 TurnSnapshot）。
- 测试：227 passed；层测试 5 项。
- 集成检查：CLI + API + 启动自检三处可用。

## 边界

- 信号是“当前数据库/事件/快照”的聚合，不替代 E2E 的统计置信区间。
- L10 的前端质量仍以手工验收为主。
- `status --tests` 会真实跑一次 pytest，耗时约 20 秒；日常可只用 `check`。
- 层注册表是代码常量；新增层需要同时补 `FLOW_EDGES`，否则校验失败。
