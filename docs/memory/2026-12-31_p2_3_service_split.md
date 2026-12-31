# P2-3 可维护性：巨型服务文件第一批拆分（2026-12-31）

## 范围与结果

按演进计划 P2-3「拆分巨型文件，保持每步有回归测试」，本轮抽离三类高内聚 Mixin：

| 原文件 | 拆分前 | 拆分后 | 新增 Mixin |
|---|---:|---:|---|
| `app/application/game_service.py` | 9217 | 8581 | `game_checkpoint_scene_mixin.py`（403 行：检查点/分头场景）<br>`game_item_channel_mixin.py`（306 行：道具/A2A 反馈/GM 私聊频道） |
| `app/application/character_agent_service.py` | 2733 | 1908 | `character_agent_rules_mixin.py`（879 行：角色卡规则生成/技能/属性/校验/摘要；`_DEFAULT_COC_NAMES` 随迁并回引） |
| `app/application/story_generator_service.py` | 2691 | 1892 | `story_graph_builder_mixin.py`（823 行：`_build_graph` 与技能/线索/证物常量表） |

- 采用 Mixin 继承复用原服务依赖与事务边界，不改变公开方法签名、调用方式与行为；
- 常量表随方法迁入并由原模块回引，保持单一真源，无重复定义；
- `platform_layers.py` 注册全部 4 个新模块；`scripts/layers.py check`：11 层 / 215 模块 PASS。

## 回归验证（隔离 MySQL 临时实例）

- 定向测试（角色 Agent/角色创建/技能/道具/私聊/暗线/案件事实/故事规划/生成约束）：
  **99 passed**
- 全量 MySQL 随机顺序 + 覆盖率：**1242 passed / 86.86%**（门禁 85%）
- 全量测试前后无行为差异；无新增迁移/接口/配置。

## 后续

P2-3 继续：`game_service.py`（8581 行）与 `tools/registry.py`（4262 行）仍有较大方法体可继续按领域切片；
后续每批保持同样流程（抽离 → layers 注册 → 定向 + 全量回归）。

## 第二批拆分（2026-12-31）

| 原文件 | 拆分前 | 拆分后 | 新增模块 |
|---|---:|---:|---|
| `app/tools/registry.py` | 4262 | 3171 | `app/tools/plugins/npc.py`（738 行：NPC 对话/修复 + 钩子事件）<br>`app/tools/plugins/world.py`（422 行：条件/特质/生命周期/休息/世界变化/标记移动/失败代价） |
| `app/application/game_service.py` | 8581 | 8146 | `game_ai_proposal_mixin.py`（296 行：AI 提案行动）<br>`game_narration_mixin.py`（188 行：叙事重掷） |

- 新插件通过 Mixin 挂载 `ToolRegistry`；新 Mixin 挂载 `GameService`；公开契约不变；
- layers 注册通过：11 层 / 219 模块 PASS；
- 定向测试 120 passed；全量 MySQL 随机顺序 + 覆盖率 **1242 passed / 86.87%**。
