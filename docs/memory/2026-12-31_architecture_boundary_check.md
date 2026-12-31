# 抽象阶段收尾检查（2026-12-31）

目标：在回到 CoC 深化前，按用户给定的 7 项清单检查“通用内核 + 规则适配 SPI + 三模式实现”的抽象底座，
确认没有带着结构洞进入 CoC 阶段。

## 结论

7 项检查全部通过；边界脚本 `scripts/architecture_boundary_check.py --strict`
输出 `passed=true`（`leak_findings=[]`、`mode_branch_findings=[]`、`spi_coverage_ok=true`、
`infra.architecture_map_docs/e2e_entries/declarative_config=true`）。
报告文件：`data/golden/eval/architecture_boundary_check_20261231.json`。

## 逐项结果

1. **共享内核纯度**：核心目录（`app/application`、`app/domain`、`app/tools`、`app/infrastructure`、
   `app/api`）中规则术语/模式名词静态扫描为 0（排除显式 allowlist 的组合根/模式配置/数据表/兼容层）。
   本轮补掉的真实泄漏：`openai_compat.py` 的 CoC 工具指引改为按工具目录后缀/规则集提示动态生成；
   `keeper_policy` 的 CoC 契约与失败前进迁入 `app/rulesets/coc7e/keeper_policy.py`，
   通用 NPC 信任函数迁入 `app/domain/npc_trust.py`；`madness_service` 迁入
   `app/rulesets/coc7e/madness_service.py`，内核经 SPI `expire_madness` 调度；
   `debug_snapshot` 契约 id 改为读规则档案；`kp_assist_quality_service` 工具名正则通用化；
   故事生成标题池移除规则特定 key。仅保留 `app/application/{keeper_policy,madness_service}.py`
   两个兼容 shim。
2. **三模式对称**：CoC / DnD / Custom(v1/v2/v3) 通过同一 `RuleSet` SPI 跑通
   创建角色 → 检定 → 状态效果 → 持久化 → 回合推进 E2E；对应 `tests/test_golden_coc.py`、
   `tests/test_golden_dnd.py`、`tests/test_custom_declarative.py`、`tests/test_golden_custom_v2.py`。
3. **无内核模式分支**：扫描 `slot/ruleset_id/descriptor.id ==/!= "coc|dnd|custom..."` 为 0；
   差异经 `RuleSetProfile` 能力矩阵与 SPI 钩子分发。
4. **SPI 覆盖**：CoC 的检定/效果/角色 schema/提示/叙事校验/角色创建/工具均有 SPI 接口；
   DnD 实现核心 8 项及可选 `narration_validation_spec` / `resolve_planned_check` /
   `apply_failure_resource_effects`；Custom v1/v2/v3 同样覆盖；角色适配器与表单适配器
   三模式均有实现。
5. **自定义平台数据驱动**：`custom_d100@3.0` 由
   `app/content/declarative/custom_d100_v3.json` 声明骰子/检定目标与成功公式/资源效果公式；
   `tests/test_custom_declarative.py` 用替代配置验证“只换 JSON 不改代码”可完成检定与状态变更 E2E。
6. **架构图谱同步**：`docs/architecture-map/` 已包含 `INDEX / spi / capabilities /
   features/{coc,dnd,custom} / e2e / contribution-discipline`；`scripts/layers.py` 11 层 / 237 模块
   全部归属并通过生成文件同步校验。
7. **评测可复用**：playtest/regression 默认规则集由 `DEFAULT_EVAL_MODE` /
   `default_eval_ruleset_id()` 决定，不写死 CoC；叙事质量中台保留 CoC 历史 SAN 评测维度作为
   兼容数据契约，规则专属指标由规则集扩展位/档案承载。后续若接入 DnD/Custom 正式评测集，
   在规则适配层补对应评测档案，不改 runner。

## Allowlist 与后续边界说明

允许名单只保留组合根/模式配置（`mode_config`、`mode_agent`、`profile_service`、
`agent_registry`、`warehouse_service`、`platform_layers`）、规则档案/能力矩阵与标签
（`ruleset_profiles`、`mode_labels`、`character_labels`、`tags`、`story_triggers`）、
工具权限与历史 API/DB 数据契约（`tools/policy.py`、`models.py`、`schemas.py`、`views.py`、
`repository.py`）、评测与诊断数据/兼容模块（`eval_service`、`narrative_quality_platform`、
`story_generation_gate`、`diagnosis_service`、`non_narrative_eval_platform`、
`narrative_eval_platform`、`story_flywheel`、`combat` 注释等）、以及本轮两个兼容 shim。
新增代码不得以此为由向共享内核塞入规则分支；确需扩展先改 SPI 并提供三模式默认实现。

## 回归结果

- 全量 MySQL 测试：`1256 passed`，覆盖率 `86.82%`（`--cov=app --cov-fail-under=85`）。
- 架构边界检查：`python scripts/architecture_boundary_check.py --strict` → `passed=true`。
- 层次治理：`python scripts/layers.py check` → 11 层 / 237 模块 PASS。
