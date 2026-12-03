# 2026-12-03 全日工作固化

> 状态：三规则平台、多人房间、角色 Agent、真实 E2E 评测、骰子动画、房间笔记本均已落地  
> 测试：`pytest -q` **130 passed**；`black --check`、`node --check` 通过  
> 最新提交：`9c5e272 feat: 聊天滚动、房间笔记本与提示节流`  
> 服务：已停止，`127.0.0.1:8900` 不再监听

## 1. 今日结论

今天把项目从“单规则灯塔原型”推进到可演示的三模式房间制平台：

- CoC 7e 兼容、D&D 5e SRD 5.1、自定义 d100 三套规则并存；
- 一个账号下三条独立档案，角色库、对局档案与偏好隔离；
- 内容包可替换，规则版本与房间锁定；
- 大厅、匹配、房间、等待区、多人准备/开局、事件可见性与重连闭环；
- 角色创建/导入/去重、角色 Agent、标签驱动故事、区域图/网格图；
- 真实 DeepSeek E2E 评测 6/6 完局；
- 全屏骰子动画、房间笔记本、聊天滚动修复、重复检定拦截与卡关提示节流。

## 2. 交付能力

### 2.1 规则与内容包

- **CoC 7e 兼容核心**：d100 roll-under、困难/极难、奖励/惩罚骰、理智、对抗、最小战斗。
- **D&D 5e SRD 5.1**：d20 检定/豁免、优势劣势、AC/HP、攻击暴击、法术位、短休/长休。
- **自定义 d100**：v1 旧版与 v2 配置化版本并存，新房间默认 v2，旧房间锁定原版本。
- 三个内置内容包：`core_coc7e`、`core_dnd5e_srd`、`custom_lighthouse`。
- 内容包 manifest 校验、路径安全、许可检查；DnD 带 CC BY 4.0 署名，CoC 只实现机制与原创表述。

### 2.2 账号、档案与大厅

- 同一账号下 `coc / dnd / custom` 三条独立档案。
- 登录后全屏“今天想玩什么？”模式选择页，选择后进入独立大厅。
- 大厅包含快速匹配、标签偏好、创建房间、开放房间、房间号/标题搜索。
- 房间设置：公开/私人、中途加入、自带卡、时长、难度、主持模式、标签、故事来源。
- 测试阶段每个档案最多保留 10 个房间，超出自动清理最旧房间。

### 2.3 多人房间与事件

- 房间状态机：`lobby → playing → paused/ended/cancelled`。
- 加入、准备、开局、暂停、继续、结束、取消。
- 仅房主可控制房间；全员准备且达到最低人数才能开局。
- 玩家可见事件过滤 DM 频道；支持 `after_seq` 补发、重连接口和 WebSocket 推送。
- LLM 调用移出数据库事务，避免长请求锁住 SQLite/轮询。

### 2.4 角色、故事与地图

- 三角色创建表单：CoC 属性/技能/背景，DnD 种族/职业/等级/属性/熟练，自定义基础属性与背景。
- 角色 Agent 支持多轮讨论并一键应用建议。
- 角色创建/导入幂等；重复角色可调用 `POST /me/characters/dedupe` 软删除。
- 每个房间独立生成 `story_instance`，预设模组只作为模板。
- 标签驱动 3 节点生成式故事，标签同时注入 Agent 上下文作为元素锚点。
- CoC / 自定义使用 zone 地图，DnD 使用 12×9 grid 网格占位；区域详情按时间、标签与线索生成。

### 2.5 Agent 可靠性与真实评测

- 两阶段行动循环：规划工具 → 执行/检定 → 按四态叙事。
- 检定四态：`critical_failure / failure / success / critical_success`，失败不会复用成功文本。
- `NarrationGuard` 拦截 NPC 秘密原文与节点 ID；LLM 异常降级为占位叙事并写 `llm.fallback`。
- 节点推进兜底：LLM 漏调 `resolve_node` 时，服务端按匹配检定/战斗自动结算。
- 提前结算拦截：只能结算当前节点；有检定但不匹配节点时拒绝；战斗只作为终局推进条件。
- 生成式故事的节点推荐技能与 Mock 检定共用同一张技能表，避免自相矛盾。
- 新增 `app/application/eval_service.py` 与 `scripts/eval_e2e.py`：
  - 三场景完整跑完建房 → 开局 → 多轮行动 → 结局；
  - 指标：完局率、回合、耗时、LLM 延迟、tokens、fallback、泄露、工具失败、自动推进。

**真实 DeepSeek 评测（2 局/场景，余额耗尽前）**

| 场景 | 完局率 | 回合 | 平均耗时 | Tokens/局 |
| --- | --- | --- | --- | --- |
| 自定义灯塔 | 100% | 4 | 14.1s | 5.2 万 |
| CoC 第十三声钟 | 100% | 4 | 14.4s | 6.6 万 |
| DnD 灰石誓约 | 100% | 4 | 14.3s | 7.1 万 |

- **6/6 完局**，0 泄露、0 fallback、0 工具失败、0 自动推进。
- 报告：`data/eval/e2e_openai_compatible_20261203_162500.md`（本地生成，已 gitignore）。

### 2.6 骰子、聊天、笔记本与提示

- 检定触发全屏骰子动画：从屏幕外飞入、3D 旋转、落地弹跳、阴影缩放、点数滚动。
- DnD 使用 d20，CoC / 自定义用两枚 d10（十位 + 个位）组成 d100；100 显示为 `00`。
- 多检定排队播放，消息 ID 去重；WebAudio 合成碰撞声；减少动态偏好下降级为淡入。
- 修复连续三次 52：`DICE_SEED=0` 改为系统随机源；测试仍用 7 保证可复现。
- 聊天区固定高度独立滚动；轮询不再抢输入框焦点，只有用户在底部时才跟随新消息。
- 房间右上角可切换“角色 / 笔记本”：
  - 笔记本按 `room_id + profile_id` 存 localStorage；
  - 支持手写、点击对话气泡记录、删除、清空；
  - 选中文本复制时不会误触。
- 重复检定拦截：
  - 同一节点记录最近几次真正掷过骰的行动与叙事；
  - 相似理由不再掷骰/推进节点，而是复述上一次叙事；
  - 纯聊天、无检定行动不拦截。
- 卡关提示：
  - 节点推进后重置计时；否则累计交互轮次；
  - 静默 ≥ 180 秒且 ≥ 3 轮后，独立发送 `hint` 消息；
  - 叙事末尾“你可以……也可以……”“你是要……还是……”会被拆成 `pending_hint`，不混进正文，也不提前暴露给前端；
  - 配置项：`HINT_IDLE_SECONDS`、`HINT_TURNS`。

## 3. 关键文件

```text
app/application/eval_service.py        真实 E2E 场景、指标与报告
scripts/eval_e2e.py                    评测 CLI（独立 SQLite 库）
app/application/game_service.py        行动循环、节点推进、重复尝试、提示节流
app/application/room_service.py        建房与房间状态初始化
app/application/context_service.py     分层上下文与内部状态清洗
app/infrastructure/llm/openai_compat.py 动态 prompt、token usage、提示约束
app/infrastructure/db/repository.py    事件消息映射（dice / hint / payload）
app/static/app.js                      骰子动画、聊天滚动、笔记本、提示渲染
app/static/index.html                  骰子层、笔记本、Toast
app/static/style.css                   骰子、滚动条、笔记本、提示样式
tests/test_eval_harness.py             E2E Mock、漏结算、提前结算拦截
tests/test_repeat_and_hints.py         重复检定、提示拆分与节流
```

## 4. 今日主要提交

| 提交 | 内容 |
| --- | --- |
| `13b4b36` ~ `4fee9f2` | Alembic 基线、规则协议、档案/规则目录、三套规则、内容包、版本锁定、档案 UI |
| `3ffcecd` / `ff467a6` | 独立检定层、四态状态机与两阶段叙事 |
| `afd4a1d` ~ `f353f96` | 模式选择页、三套独立大厅、大厅/对局拆分 |
| `6f16b84` ~ `f336af6` | 房间上限、独立故事、偏好匹配、角色创建 Agent、多人 P0 |
| `ef84e57` ~ `f947261` | 标签驱动建房、房间设置、角色入口、地图详情、标签收敛、角色幂等 |
| `43e6fe9` / `0f2c985` | 真实 E2E 评测框架、节点推进兜底、评测结果 |
| `ec2edbb` ~ `e07442c` | 骰子飞入动画、随机种子、双 d10、动画时长 |
| `9c5e272` | 聊天滚动、房间笔记本、重复检定拦截、提示节流 |

完整历史：`git log --oneline`。

## 5. 验证

```bash
pytest -q
black --check app tests migrations scripts
node --check app/static/app.js
python scripts/eval_e2e.py --mock
python scripts/eval_e2e.py --repeats 2
```

- 全量：**130 passed**
- 真实 DeepSeek：**6/6 完局**
- 服务已停止；重新启动：
  `nohup .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8900 > data/uvicorn.log 2>&1 &`

## 6. 已知问题

1. **GitHub 推送**：`github.com:443` 当前被重置/超时；`api.github.com` 正常，SSH 可连但本机 key 未加入 GitHub。
2. **DeepSeek 余额**：余额耗尽时返回 402，评测会把错误计入 `LLM 错误`，叙事降级为占位，不 500。
3. **分支**：关键节点仍是线性 `links`；部分模组有 2 个 ending 摘要，但 `resolve_node` 固定取 `endings[0]`，尚无真正多结局分支。
4. **笔记本**：目前是本机 localStorage，不同步给其他玩家。
5. **登录**：仍是 demo 用户 + 三档案切换，未接真实邮箱/密码登录。
6. **规则深度**：DnD 只覆盖 SRD 5.1 入门子集；CoC 只覆盖核心机制与原创表述。
7. **存储**：仍为 SQLite，未接 MySQL/Redis/MinIO。
8. **提示**：叙事末尾引导句靠规则启发式拆分，复杂表述可能漏拆；LLM 仍可能生成不在模式内的建议。

## 7. 下一步

1. 配置 GitHub SSH key 并推送当前分支。
2. DeepSeek 余额恢复后跑 10 局评测，记录完局率、泄露探针、成本与延迟。
3. 实现真正的多结局/节点分支选择，而不是固定 `endings[0]`。
4. 角色库编辑与 `character_revision` 接入；对局档案导出与赛后 10 分钟流程。
5. 真实登录 + 三档案绑定；档案级配额与偏好。
6. 房主 DM 双频道、好友、语音、墓地。
7. 评估笔记本是否升级为服务端共享房间笔记。
8. 发布前把对外名称改为中性名（宇宙恐怖 d100 / d20 奇幻）。
