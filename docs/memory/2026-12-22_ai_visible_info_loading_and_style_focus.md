# AI 可见信息、生成等待反馈与黄金集结构导向（2026-12-22）

## 一、AI 玩家可见信息公开，完整卡继续隐藏

- 之前为了隐藏 AI 角色内容，成员视图把 AI 的姓名/头像/展示信息也清空了；调整如下：
  - `GameService._member_views` 新增公开投影 `_public_character_projection(sheet)`：
    - 返回 `name`、`occupation`、`avatar`、`summary`（`background.personal_description` /
      `background.ideology` / `story` 截断）；
    - **不包含** `secret_line`、属性、技能、背包、暗线或完整卡；
  - 生成式 AI 成员视图继续保留 `character_hidden=true`（表示完整卡不开放），但
    `display_name`、`character_name`、`character_avatar`、`character_occupation`、`character_summary`
    均为真实可见信息；
  - `GameService.get_member_character` 对 AI 返回 `public_only=true` 的公开卡（name/occupation/avatar/story），
    不再直接 403，也不返回完整属性/技能/暗线；
  - 地图 token 与 `member.joined` / `character_changed` 事件使用 AI 角色姓名（缺失时回退 `AI 同伴 N`）。
- 前端：
  - 旧版等待区成员卡、底部角色预览、AI 卡片显示角色名/职业/公开摘要/头像，不再显示“角色内容不可见”；
  - React 成员列表显示 `character_name` 与 `character_occupation`，新增 `character_occupation` /
    `character_summary` 类型字段。

## 二、生成中的加载反馈

- 全局光标：
  - 旧版新增 `setWaitingCursor(active)` 与 `body.cursor-waiting` 样式（`cursor: progress !important`）；
  - React 在 `runAction` / 成员行“重新生成角色”期间给 `body` 添加/移除 `cursor-waiting`。
- 按钮反馈：
  - 旧版“添加 AI 玩家”请求期间变为禁用 + “添加中…”，成功后由 render 恢复；
  - 旧版“重新生成角色”期间变为 “生成中…”；创建角色弹窗自动推荐/筹备候选角色生成期间同样设置
    加载光标和“生成中…”按钮文案；
  - React “添加 AI 玩家”按钮使用 `addingAi` 显示 “添加中…”；成员行“重新生成角色”显示 “生成中…”。

## 三、文本风格检查与黄金集结构导向

- 检查发现：
  - 旧版提示/模板中存在可被模型放大的“台账/记录/纸页”措辞（`openai_compat` 叙事信号提示、确定性线索模板、
    `resource` 标题词、草稿 prompt）；
  - Golden judge 历史样本的玩家可见文本里“账本/账册/登记簿/清单/纸页”类意象复用明显，但黄金集应校准
    **转折、线索数量与叙事结构**，不应成为文风模仿目标。
- 调整：
  - `openai_compat`：
    - 叙事信号提示改为“新事实由工具写入状态字段，并保留来源与状态标记”（去掉“台账/记录”影像）；
    - 系统提示新增“避免反复堆叠同一类意象（如账本、登记簿、档案、纸页、记录等）”，用不同场景/物件/人物承载线索；
  - `StoryGeneratorService`：
    - `resource` 标题词由“账本”改为“凭据”；标题模板“关于…的记录”改为“传闻”；
    - document 线索/关键句/来源说明改为“书面材料/凭据”，减少重复纸页记录意象；
    - draft LLM prompt 增加避免账本等单一意象的约束；
  - `StoryStageLLM` characters/outline 阶段说明加入线索意象多样性要求；
  - `StoryReviewService` 新增软告警 `style.ledger_motif_repetition`：故事中账本/账簿/账册/台账/账目/
    登记簿/记录簿/流水账出现 ≥2 次时提示（warning，不是硬门槛）；
  - `StoryJudgeService`：
    - `_SYSTEM` 明确优先比较叙事结构（关键转折、线索数量与证据链、节点推进与因果），
      不因长度/文采/固定意象（账本、登记簿、档案、纸页记录）加分，黄金集不是文风模仿目标；
    - `surprise` / `complexity` 维度描述改为结构导向；
    - 新增 `structure_summary(story)`，并在 `render_story_for_judge` 前置“结构摘要”
      （回合/线索/节点/检定/结局计数）；
  - `story_eval_service.golden_report` 新增 `structure` 字段（复用 `structure_summary`），
    将黄金集比较落到结构指标。

## 四、验证

- 新增/更新测试：
  - `tests/test_character_agent_persistence_and_ai.py`：AI 公开信息可见、`get_member_character` 只返回公开卡、
    重新生成后名字变化；前端/样式断言；
  - `tests/test_story_judge.py`：结构摘要、judge 提示词结构导向与非文风指令；
  - `tests/test_story_eval.py`：黄金集报告含结构指标；
  - `tests/test_story_review_architecture.py`：重复账本意象触发软告警。
- 全量测试：**1012 passed**。
- 分层：`scripts/layers.py check` PASS（11 层 / 160 模块）。
- 前端：旧版与 React 构建通过。
- 真实模型平台 E2E：`data/golden/eval/platform_feature_map_e2e_20261222.json`
  - `passed=true`
  - `roleplay_story_recommendation_real`：
    - `ai_visible_info=true`、`ai_character_name=Martin Oyelaran`、`ai_character_occupation=自由调查记者`
    - `ai_add_button_busy_label=true`、`ai_add_cursor_waiting=true`
    - `ai_regenerate_visible_info=true`、`ai_regenerate_button_busy_label=true`、`ai_regenerate_cursor_waiting=true`
    - `manual_ai_edit_status=403`
  - 功能图谱已更新：31/31 verified。
- 服务已重启：http://127.0.0.1:8904/、http://127.0.0.1:5192/。
