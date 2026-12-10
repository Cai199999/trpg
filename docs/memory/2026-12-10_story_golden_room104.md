# 2026-12-10 真实对局故事黄金集（房间 104）

## 目的

把一局真实模型试玩固化为可逐回合对照的故事黄金集，避免以后只凭
“接口 200、节点推进、结局出现”判断平台是否正常。

## 数据

- 文件：`data/golden/stories/the_sleepless_castle_room104.json`
- 索引：`data/golden/stories/manifest.json`
- 导出脚本：`scripts/export_story_golden.py`
- 房间：104（黑鸦堡的雨夜，真实 `deepseek-flash`）
- 结果：16 次玩家行动，`ending_cost`

## 结构

- `source`：模组、规则、开始/结束时间；
- `observed`：行动数、检定、AI 发言分布、节点路径、道具、结局、质量标记；
- `expectations`：回归目标，不是历史表现；
- `turns`：按 `action.declared` 分组的逐回合视图；
- `events`：完整事件流；
- `review`：逐回合阅读后的评价与已知偏差。

## 历史偏差（作为回归目标）

- 一回合最多 2 次公开检定（现已改为最多 1 次）；
- 每轮叙事最多 6 条 AI 发言（现已改为最多 1 名相关 AI、1 条合并消息）；
- `kn_01` 失败分支到 `kn_03`，`kn_02` 镜厅未解决；
- 16 次行动才到 `ending_cost`，节奏偏长；
- 公共背包和 token 问题已在本轮修复，黄金集保留修复前状态作为对照。

## 使用方式

- 新真实模型对局逐回合读 GM 叙事，核对检定兑现、失败代价、分支、AI 发言；
- 不逐字 diff 文案，对照结构、节奏和边界；
- 新增样本用 `scripts/export_story_golden.py` 导出后补 `review`。

## 验证

- `tests/test_story_golden.py`：黄金集 schema、回合覆盖、回归目标。
- 全量测试：`598 passed`（新增 3 个黄金集测试后）。
