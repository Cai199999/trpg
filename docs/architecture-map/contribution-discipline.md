# 改动归属纪律与触发条件（回 CoC 后同样适用）

## 1. 每次改动先判归属

1. **这是 CoC 独有规则/文案/指标吗？**（SAN、幸运/推骰、职业技能点、CoC 工具、
   Keeper 失败前进、KP 辅助 rubric 等）
   → 只改 `app/rulesets/coc7e/`、CoC 专属 domain/application 模块或 `core_coc7e` 内容包。
2. **这是三平台都成立的能力吗？**（例如新效果类型、新钩子、新状态字段、新工具协议）
   → 先改 SPI 接口（`app/domain/rulesets/base.py` / `spi.py`）+ 更新能力矩阵/profile，
   再给 CoC/DnD/Custom 提供实现或明确默认空实现，保证三模式可编译、E2E 通过。
3. **只和某个模式的展示/表单/配置有关？**
   → 改该模式的 adapter（`app/rulesets/<mode>/character_rules.py` 等）或内容包数据，
   不改共享服务分支。
4. **禁止**：在共享内核新增 `if ruleset_id == ...` / `slot == "coc"` / `"san"` 字面量分支；
   发现必须加分支，说明应补 SPI 或数据配置。

## 2. 什么时候回头检查 DnD / 自定义

- **触发条件 A**：CoC 改动新增/修改了 SPI 能力或底座钩子 → 跑一遍
  `scripts/architecture_boundary_check.py --strict` + 三模式 E2E 回归，确认 DnD/Custom 不被破坏。
- **触发条件 B**：DnD 或自定义出现真实用户/真实模组需求 → 再投入模式垂直深耕；
  当前保持“最小可运行 + 垂直切片通过”即可。
- 非触发条件下不为 DnD/自定义提前堆功能。

## 3. 每次改动 DoD

- 对应 E2E 测试通过（必要时补三模式对称断言）；
- 全量 MySQL 随机顺序 + 覆盖率门禁 ≥85%；
- `scripts/layers.py check` + `scripts/architecture_boundary_check.py --strict` 通过；
- 同步更新本目录对应 SPI/能力/feature/e2e 文档与 `docs/architecture/COC_LAYER_AUDIT.md`。
