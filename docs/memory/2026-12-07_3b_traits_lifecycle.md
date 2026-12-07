# 2026-12-07 3B 特质、条件与硬核生命周期

## 结果

CoC 垂直切片的角色持久化层落地：特质、条件、冒险次数、硬核死亡、永久疯狂、
墓地与角色面板形成闭环。

- 分支：`feat/coc-3a-item-container`
- 全量测试：`377 passed`

## 实现

| 能力 | 位置 |
| --- | --- |
| 特质 schema | `app/domain/traits.py` |
| 特质服务 | `app/application/trait_service.py` |
| 事件解除 | `resolve_node` 结算时自动移除 `until_event:<node_id>` |
| 冒险结算 | `app/application/adventure_settlement_service.py` |
| 特质工具 | CoC `trait_grant` / `trait_remove` / `trait_expire` |
| 条件工具 | CoC `coc_condition`，顶层与 `combat.conditions` 同步 |
| 生命状态 | `coc_lifecycle`：`death` / `permanent_madness` |
| 冒险次数 | `character.adventure_count`，迁移 `0020` |
| 硬核死亡 | 回滚属性、保留特质、清空背包、角色进墓地 |
| 永久疯狂 | 角色状态 `permanent_madness`，不可进入新冒险 |
| 墓地 | CoC 默认关闭；只显示带 `dead` 标签的硬核死亡角色 |
| 面板 | 状态/特质分区；特质卡配色图标，显示来源、剩余次数、可否解除、可见性 |
| 测试 | `tests/test_traits.py` |

## 口径

- 多人关键道具已定案：**全队一件**，公共背包单实例，相关角色有使用权；
- 特质只绑角色，存放于角色卡 `traits`；
- `permanent` / `adventures:N` / `until_event:<id>` 三种生命周期；
- 永久且携带属性的特质只允许硬核房间；
- 特质效果通过 `EffectService` 应用，移除时按 `applied_effects` 整体回滚；
- 同 `trait_id` 不重复，支持 `ignore/replace/stack/max`；
- 死亡要求 HP=0；永久疯狂要求 SAN=0 或 `permanent_madness_trigger`；
- AI 只能调用引擎工具，不能直接写死亡/永久疯狂；
- 非硬核死亡回滚到开局快照，不写永久属性残留；
- 硬核死亡保留特质、清空背包、角色进墓地，不做存档/回退。

## 验证

- 特质效果应用与移除回滚；
- 标准房间拒绝永久带属性特质，硬核房间允许；
- 条件写入顶层并同步 `combat.conditions`；
- `adventures:1` 在冒险结束过期并回滚效果；
- 硬核死亡后角色状态、背包、特质、冒险次数与墓地；
- 永久疯狂写入硬状态；
- 死亡/永久疯狂角色不能再进新冒险；
- 全量 377 项测试通过。

## 未做

- 3D 账号资产按档案/规则隔离与迁移（见 `2026-12-07_account_asset_isolation.md`）。
