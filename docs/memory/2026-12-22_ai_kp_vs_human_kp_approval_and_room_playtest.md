# 2026-12-22 AI-KP / 人类 KP 模式的 AI 玩家审批、可见性与真实试玩

## 模式差异（已实现并验收）

- **AI-KP 模式（`dm_mode=False`）**
  - 创建 AI 玩家时由角色 Agent 完整生成角色卡，直接写入 `approved` 且 `ready=True`，无需房主批准，也不进入审批流。
  - 生成式故事中 AI 角色的完整卡继续对房主隐藏，只公开姓名、职业、头像、主题色和公开摘要。
  - 角色 Agent 已负责角色完整性、房间内姓名/主题色去重与头像生成；房间级 AI 调度复用现有的 `AIDirectorAgent`（只接收公开信息选择发言者），本轮不新增房间 Agent。
- **人类 KP + AI 辅助模式（`dm_mode=True`）**
  - 添加 AI 玩家（生成式与预设故事一致）时角色卡为 `approval_status="pending"`、`ready=False`，界面显示“待批准/未准备”，必须由人类 KP 点击批准；批准后 AI 自动进入已准备，退回则保持未准备。
  - 重新生成 AI 角色后会重新回到待审批状态（`pending`、`ready=False`），避免绕过 KP 审核。
  - 该模式下，`get_member_character` 向人类 KP 返回完整角色卡；AI 玩家与其他人类扮演角色的暗线、属性、技能、关系/背景等全部可见（不再走 `public_only` 或剥离 `STORY_PRIVATE_CHARACTER_FIELDS`）。
  - 前台：legacy 等待区对 AI 也显示批准/退回/查看卡，角色卡抽屉展示完整字段与完整 JSON；React 等待区仅在人类 KP 模式显示审批徽标/按钮，并新增“查看卡”弹窗。

## 验证

- 全量测试：`1021 passed`；层级检查：11 层 / 161 模块 PASS。
- 前端构建：legacy `npm run build`、React `npm --prefix web run build` 均通过。
- 人类 KP 审批与完整可见性真实浏览器验证：
  `data/golden/eval/human_kp_ai_approval_ui_20261222.json`（room 179，添加 AI 后 `pending/ready=false/character_hidden=false`，批准后 `approved/ready=true`，查看卡显示完整背景/暗线/属性/技能/物品）。
- 当前房间真实交互试玩（Playwright 操作真实房间页 + 真实 `deepseek-flash` 模型）：
  - 房间：170《别相信镜子》，AI-KP 调查模式；房主通过角色 Agent 界面生成并保存“诺拉·芬奇”。
  - 4 轮交互行动，均返回真实 KP 叙事与骰子/工具结果，未触发模型降级（`narrative.completed.progress.fallback=false`），推进至 `kn_03`，获得线索 `clue_01`、`clue_02a`，最后理智检定失败 `SAN 40→39`。
  - 证据：`data/golden/eval/interactive_playtest_room170_20261222.json`。
