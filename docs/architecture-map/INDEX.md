# 架构图谱索引（trpg-agent）

> 本目录是抽象阶段收尾后的架构导航入口；修改底座/SPI/模式适配器时同步更新本目录。
> 详细审计见 `docs/architecture/COC_LAYER_AUDIT.md`，层次清单见 `docs/architecture/PLATFORM_LAYERS.md`。

## 1. 三层结构

1. **通用内核（三平台共享）**：会话/回合、事件溯源、快照、任务队列、Agent Runtime、
   工具调用协议/权限、上下文预算、编排、安全、RAG/记忆、Trace/预算、评测/LLMOps。
2. **规则适配层（SPI + 实现）**：`app/domain/rulesets/base.py` + `spi.py` +
   `app/rulesets/{coc7e,dnd5e,custom_d100}/`。
3. **模式专属实现**：CoC/DnD/Custom 的规则、角色创建/表单适配器、内容包与专属指标。

## 2. 文档入口

- [`spi.md`](spi.md)：RuleSet SPI 与可选钩子、三模式实现覆盖表
- [`capabilities.md`](capabilities.md)：能力矩阵与模式档案（`ruleset_profiles.py`）
- [`features/coc.md`](features/coc.md)：CoC 模式能力与边界
- [`features/coc-capability-card.md`](features/coc-capability-card.md)：CoC 能力边界卡与评测集（黄金剧本/程序化自动玩家/红线集/30+ 回合对账）
- [`features/dnd.md`](features/dnd.md)：DnD 模式能力与边界
- [`features/custom.md`](features/custom.md)：自定义模式（含 v3 声明式）
- [`e2e.md`](e2e.md)：三模式 E2E/切片入口与验收产物
- [`contribution-discipline.md`](contribution-discipline.md)：后续改动的归属判定与触发条件
- `docs/architecture/FEATURE_MAP.md`：平台功能图谱（由 E2E 报告生成）

## 3. 当前状态摘要

- 底座剥离：已完成规则术语/分支外提（`registry.py`、`narration_validator.py`、
  `context_service.py`、`character_service.py` 等已改为经 SPI/适配器调用）。
- 三模式对称性：CoC / DnD / 自定义均通过同一 `RuleSet` SPI 跑通
  创建角色 → 检定 → 状态变更 → 落库 → 回合推进 E2E（见 `e2e.md`）。
- 声明式自定义：`custom_d100@3.0` 可由 JSON 定义骰子/检定公式/属性/资源/效果并跑通，
  无需改代码（`app/content/declarative/custom_d100_v3.json`）。
- 架构边界检查脚本：`scripts/architecture_boundary_check.py`（报告输出
  `data/golden/eval/architecture_boundary_check_20261231.json`）；收尾检查结论见
  `docs/memory/2026-12-31_architecture_boundary_check.md`。
