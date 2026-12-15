# 2026-12-15 预设故事分级与建房修复

## 1. 其他预设角色无法建房（根因修复）

- 现象：选择《黑鸦堡的雨夜》中非默认预设角色（如艾达/卢卡斯/玛拉）建房失败；默认威廉正常。
- 根因：只有《黑鸦堡的雨夜》开启 `inventory_as_items`，角色随身物品写入 `item_instance.source_type="character_inventory"`（19 字符）；模型与 MySQL 列均为 `varchar(16)`，MySQL 严格模式抛 `DataError: Data too long for column 'source_type'`，接口返回 500。SQLite 不校验长度，单测未暴露。
- 修复：
  - `ItemInstance.source_type` 扩为 `String(32)`；
  - 新增迁移 `0027_widen_item_source_type`（batch alter，SQLite/MySQL 均适用），已随服务重启应用到四库。

## 2. 预设故事分级（数据驱动）

- 模组新增 `preset_tier`（`full` / `semi`），写入模组 JSON 与 `ModuleData`/内容摘要/大厅/房间视图：
  - `the_sleepless_castle`：`full`（完全预设）；
  - `the_thirteenth_bell`、`the_grey_stone_oath`、`lighthouse_30`：`semi`（半预设）。
- 完全预设：
  - 建房弹窗复用现有界面，仅保留可见性、难度、主持模式；隐藏预设角色选择与房间规则；
  - 默认且后端强制 `allow_late_join=false`、`allow_custom_character=false`；
  - 创建阶段不传角色，服务端默认本故事首个预设角色，等待区可在四名预设角色间切换；
  - 角色解析仍只接受本模组预设角色，自定义/带入角色返回 `PRESET_CHARACTER_REQUIRED`。
- 半预设：
  - 保留预设角色选择与房间规则设置；
  - 允许玩家自建/自带角色（`inline`/`library`），等待区显示“＋ 新角色”与角色库；
  - 准备校验不再要求全员使用本模组预设角色。
- 未新增任何页面或弹窗，只调整现有 `#create-room-modal` 与等待区逻辑。

## 3. 验证

- 全量测试：`667 passed`（含新增 `tests/test_preset_tiers.py`、迁移列宽断言）。
- MySQL 实测：四库 `item_instance.source_type` 均为 `varchar(32)`；以 `ada_morrow` 创建黑鸦堡房间返回 200。
- 浏览器实测（Portal 8900）：
  - 黑鸦堡卡片显示“完全预设”；选中后仅可见性/难度/主持模式可见，规则关闭；建房进入等待区，角色下拉仅四名预设角色，切换艾达成功；
  - 第十三声钟卡片显示“半预设”；预设角色与房间规则可见，自带卡默认开启；等待区出现“＋ 新角色”。
