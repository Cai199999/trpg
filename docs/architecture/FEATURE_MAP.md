# TRPG Agent 平台功能图谱

> 本文件由 `scripts/platform_feature_map.py update` 根据真实 E2E 报告自动生成，请勿手改；功能定义维护在 `docs/architecture/feature_map.json`。

基于真实运行服务 + 浏览器 E2E（真实 deepseek-flash 模型）验证的平台功能图谱。feature 的 steps 对应 E2E 报告的步骤键；后续新增功能只需在 registry 增补节点并补充/复用 E2E 步骤，再运行 scripts/platform_feature_map.py update。

## 最近一次真实 E2E 运行

- 运行时间：`2026-12-22T06:19:11.276Z`（图谱更新：`2026-12-22T06:22:45.539848+00:00`）
- 旧版前端：`http://127.0.0.1:8904` · React：`http://127.0.0.1:5192`
- 模型：`deepseek-flash` / `deepseek-flash`（provider `openai_compatible`）
- 报告：`data/golden/eval/platform_feature_map_e2e_20261222.json` · 总结果：PASS

## 图谱

```mermaid
flowchart LR
  subgraph L1["L1 入口、接口与账号"]
    health_catalog["✅ 服务健康检查与规则/内容目录"]
    auth_session["✅ 真实账号注册与登录会话"]
    portal_modes["✅ 三模式入口（CoC / DnD / 自定义）"]
  end
  subgraph L2["L2 大厅、房间与席位"]
    lobby_hub["✅ 大厅检索、标签筛选与快速匹配"]
    lobby_drawers["✅ 角色库 / 局外仓库 / 好友入口"]
    room_create_options["✅ 创建房间选项（故事来源/主持模式/玩法模式）"]
    play_mode_investigation["✅ 调查模式：角色只作调查员层次、默认不注入"]
    play_mode_roleplay["✅ 饰演模式：角色与故事高耦合、默认注入"]
    waiting_room_flow["✅ 等待区成员、准备与开局"]
    waiting_chat["✅ 等待区聊天"]
    preset_host_dm["✅ 预设故事 + 房主主持人跳过故事筹备"]
    preset_investigator_rule["✅ 预设故事隐藏玩法模式选择；非预设角色视为调查员默认不注入"]
    kp_injection_policy["✅ 人类 KP 注入策略（优先级高于玩法模式默认）"]
  end
  subgraph L4["L4 故事准备与内容包"]
    prep_candidates["✅ 筹备候选角色：按需生成、选用与暗线可见性"]
    story_generation["✅ 生成式故事 draft 与开局正式故事（真实模型）"]
    story_prep_modal["✅ 故事筹备横版弹窗与真实筹备对话"]
    prep_character_agent["✅ 筹备 Agent 调用角色 Agent 生成候选角色"]
    publish_room["✅ 确认筹备稿并发布房间"]
  end
  subgraph L5["L5 对局编排与主持"]
    game_start_opening["✅ 开局与开场叙事（真实模型）"]
    action_sse_real["✅ 玩家行动提交、SSE 流式与真实模型回合叙事"]
    game_sidebar["✅ 对局侧栏：角色面板、背包、地图、笔记本"]
  end
  subgraph L10["L10 双前端（Legacy HTML + React）"]
    react_frontend["✅ React 独立前端入口、大厅与建房弹窗"]
    legacy_frontend["✅ 旧版 HTML/JS 前端完整主流程"]
  end
  subgraph L11["L11 跨层治理与待补 E2E"]
    feature_map_update["✅ 功能图谱 E2E 报告自动更新链路"]
    gm_assist_host_dm["✅ 人类 KP 的 AI 辅助与角色审批"]
    ending_and_retain["✅ 对局结束、赛后评价与保留角色"]
    split_scenes_multiplayer["✅ 多人/分头场景与独立行动隔离"]
    items_warehouse_flow["✅ 道具背包使用与局外仓库流转"]
    feedback_flywheel["✅ 玩家反馈采集与飞轮评测"]
    story_blueprint_longform["✅ 故事蓝图阶段审批与长档分层生成"]
    ending_modal_choices["✅ 终局节点与结局弹窗"]
  end
  health_catalog --> auth_session
  auth_session --> portal_modes
  portal_modes --> lobby_hub
  lobby_hub --> lobby_drawers
  auth_session --> room_create_options
  room_create_options --> play_mode_investigation
  room_create_options --> play_mode_roleplay
  room_create_options --> waiting_room_flow
  waiting_room_flow --> waiting_chat
  room_create_options --> preset_host_dm
  room_create_options --> preset_investigator_rule
  play_mode_roleplay --> prep_candidates
  play_mode_roleplay --> kp_injection_policy
  room_create_options --> story_generation
  play_mode_roleplay --> story_prep_modal
  story_prep_modal --> prep_character_agent
  story_prep_modal --> publish_room
  waiting_room_flow --> game_start_opening
  story_generation --> game_start_opening
  game_start_opening --> action_sse_real
  game_start_opening --> game_sidebar
  portal_modes --> react_frontend
  portal_modes --> legacy_frontend
  waiting_room_flow --> gm_assist_host_dm
  action_sse_real --> ending_and_retain
  game_start_opening --> split_scenes_multiplayer
  game_sidebar --> items_warehouse_flow
  story_generation --> story_blueprint_longform
  action_sse_real --> ending_modal_choices
  classDef verified fill:#12351f,stroke:#67e0a3,color:#d9ffe7
  classDef partial fill:#3a2f12,stroke:#f5b942,color:#fff0cc
  classDef failed fill:#3a1717,stroke:#ff7b72,color:#ffe1de
  classDef not_covered fill:#1b2028,stroke:#4a5568,color:#aab3c0
  classDef missing_step fill:#3a1717,stroke:#ff7b72,color:#ffe1de
  class health_catalog,auth_session,portal_modes,lobby_hub,lobby_drawers,room_create_options,play_mode_investigation,play_mode_roleplay,waiting_room_flow,waiting_chat,preset_host_dm,preset_investigator_rule,prep_candidates,kp_injection_policy,story_generation,story_prep_modal,prep_character_agent,publish_room,game_start_opening,action_sse_real,game_sidebar,react_frontend,legacy_frontend,feature_map_update,gm_assist_host_dm,ending_and_retain,split_scenes_multiplayer,items_warehouse_flow,feedback_flywheel,story_blueprint_longform,ending_modal_choices verified
```

## 功能明细

### L1 入口、接口与账号
_账号注册/登录、三模式门户、健康检查与规则目录、React 独立入口_

| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |
| --- | --- | --- | --- | --- |
| **服务健康检查与规则/内容目录** | ✅ 已验证 | GET /health · GET /api/v1/rulesets | `health_api` |  |
| **真实账号注册与登录会话** | ✅ 已验证 | POST /api/v1/auth/register · 旧版登录门 / React 注册 | `legacy_login_modes`、`react_lobby_modal` |  |
| **三模式入口（CoC / DnD / 自定义）** | ✅ 已验证 | 模式选择页（旧版 .mode-card / React ModePage） | `legacy_login_modes`、`react_lobby_modal` |  |

### L2 大厅、房间与席位
_大厅检索与标签、快速匹配、角色库/局外仓库/好友、建房选项、等待区、玩法模式与 KP 注入_

| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |
| --- | --- | --- | --- | --- |
| **大厅检索、标签筛选与快速匹配** | ✅ 已验证 | 大厅房间列表 / 快速匹配弹窗 / 标签筛选 | `lobby_hub` |  |
| **角色库 / 局外仓库 / 好友入口** | ✅ 已验证 | 大厅顶栏抽屉：我的角色、局外仓库、好友 | `lobby_hub` |  |
| **创建房间选项（故事来源/主持模式/玩法模式）** | ✅ 已验证 | POST /api/v1/rooms · 建房弹窗 | `create_room_options`、`react_lobby_modal` |  |
| **调查模式：角色只作调查员层次、默认不注入** | ✅ 已验证 | play_mode=investigation · 玩家侧隐藏注入切换 | `create_room_options`、`investigation_room_real` |  |
| **饰演模式：角色与故事高耦合、默认注入** | ✅ 已验证 | play_mode=roleplay · 横版筹备与候选角色 | `create_room_options`、`roleplay_prep_modal_real` |  |
| **等待区成员、准备与开局** | ✅ 已验证 | 等待区成员列表 / 准备按钮 / 开始游戏 | `investigation_room_real` |  |
| **等待区聊天** | ✅ 已验证 | 等待区聊天输入框 | `investigation_room_real` |  |
| **预设故事 + 房主主持人跳过故事筹备** | ✅ 已验证 | story_source=preset + dm_mode=true | `preset_host_dm_skip_prep` |  |
| **预设故事隐藏玩法模式选择；非预设角色视为调查员默认不注入** | ✅ 已验证 | 创建房间弹窗（旧版/React）+ 房间注入策略 | `preset_host_dm_skip_prep`、`react_lobby_modal` | E2E 验证预设故事下不显示玩法模式选择、非预设提示可见；后端注入规则由单测覆盖：预设角色沿用默认，非预设角色默认 none，KP 显式覆盖优先。 |
| **人类 KP 注入策略（优先级高于玩法模式默认）** | ✅ 已验证 | PUT /rooms/{id}/story-injection · 等待区 KP 注入下拉 | `roleplay_prep_modal_real` |  |

### L4 故事准备与内容包
_生成式故事 draft/正式故事、故事筹备横版对话、筹备候选角色生成、发布房间_

| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |
| --- | --- | --- | --- | --- |
| **筹备候选角色：按需生成、选用与暗线可见性** | ✅ 已验证 | POST /rooms/{id}/prep-characters/generate · 横版筹备弹窗 / 等待区 | `roleplay_prep_modal_real` |  |
| **生成式故事 draft 与开局正式故事（真实模型）** | ✅ 已验证 | POST /rooms 生成 draft · 开局 finalize 正式故事 | `investigation_room_real` |  |
| **故事筹备横版弹窗与真实筹备对话** | ✅ 已验证 | POST /rooms/{id}/story-chat · 横版弹窗（左对话/右候选+发布） | `roleplay_prep_modal_real` |  |
| **筹备 Agent 调用角色 Agent 生成候选角色** | ✅ 已验证 | POST /rooms/{id}/prep-characters/generate（真实角色 Agent） | `roleplay_prep_modal_real` |  |
| **确认筹备稿并发布房间** | ✅ 已验证 | POST /rooms/{id}/publish | `roleplay_prep_modal_real` |  |

### L5 对局编排与主持
_开局开场、行动 SSE、真实模型叙事、骰子/检定消息、侧栏角色/背包/地图/笔记本_

| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |
| --- | --- | --- | --- | --- |
| **开局与开场叙事（真实模型）** | ✅ 已验证 | POST /rooms/{id}/start · 开场旁白 | `investigation_room_real` |  |
| **玩家行动提交、SSE 流式与真实模型回合叙事** | ✅ 已验证 | POST /rooms/{id}/actions/stream · 行动输入框 | `investigation_room_real` |  |
| **对局侧栏：角色面板、背包、地图、笔记本** | ✅ 已验证 | 侧栏角色 / 背包 / 地图 / 笔记本 | `investigation_room_real` |  |

### L10 双前端（Legacy HTML + React）
_旧版 HTML/JS 与 React 独立构建共用同一套 API 与账号体系_

| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |
| --- | --- | --- | --- | --- |
| **React 独立前端入口、大厅与建房弹窗** | ✅ 已验证 | React Vite 前端（与旧版共用 API 与账号） | `react_lobby_modal` |  |
| **旧版 HTML/JS 前端完整主流程** | ✅ 已验证 | app/static 旧版入口（legacy 模式） | `legacy_login_modes`、`lobby_hub`、`investigation_room_real`、`roleplay_prep_modal_real` |  |

### L11 跨层治理与待补 E2E
_功能图谱更新链路，以及尚未纳入本次真实 E2E 的平台能力（待后续补步骤）_

| 功能 | 状态 | 入口 | E2E 步骤 | 说明 |
| --- | --- | --- | --- | --- |
| **功能图谱 E2E 报告自动更新链路** | ✅ 已验证 | scripts/platform_feature_map_e2e.cjs + scripts/platform_feature_map.py | — | 由本次交付的脚本与报告产物验证；不单独消耗 LLM 步骤。 |
| **人类 KP 的 AI 辅助与角色审批** | ✅ 已验证 | GM Assist 面板 / 角色审批 | `host_dm_multiplayer_gm_assist` | 覆盖：第二玩家加入、角色批准、开启行动审批、人类 KP AI 辅助真实回复、批准玩家行动。 |
| **对局结束、赛后评价与保留角色** | ✅ 已验证 | 结束对局 / 赛后反馈面板 / 保留角色 | `ending_retain_real` | 覆盖：结束对局 → 赛后评分提交 → 保留角色入库；终局节点结局弹窗另见待补节点。 |
| **多人/分头场景与独立行动隔离** | ✅ 已验证 | 分头场景 / solo 行动 | `host_dm_multiplayer_gm_assist` | 覆盖：双浏览器上下文（KP + 第二玩家）加入/批准/开局，玩家单独行动后出现分头场景；第三方视角隔离未覆盖。 |
| **道具背包使用与局外仓库流转** | ✅ 已验证 | 背包 / 局外仓库 / 存取 | `items_warehouse_real` | 覆盖：CoC 全预设《黑鸦堡的雨夜》局内个人背包（4 件随身物品）→ 存入账号仓库 → 移入背包 → 移回仓库（真实 UI）。 |
| **玩家反馈采集与飞轮评测** | ✅ 已验证 | 赞/踩反馈 / 飞轮报告 | `investigation_room_real`、`ending_retain_real` | 覆盖：单条 Agent 输出赞/踩反馈与赛后分维度评分；离线飞轮评估由 CI/脚本另外验证。 |
| **故事蓝图阶段审批与长档分层生成** | ✅ 已验证 | Blueprint / Longform / 分层 LLM | `blueprint_longform_api` | 通过已认证真实 API 验证：蓝图阶段驳回/批准、整份批准与锁定、长篇 8 环节启动/记录/顺序守卫/批准；无独立前端页面。 |
| **终局节点与结局弹窗** | ✅ 已验证 | 终局节点 resolve / 结局弹窗 / 末尾评价入口 | `ending_modal_real` | 覆盖：预设《灯塔最后一夜》真实推进到终局节点，结局徽标、尾声入口与结局弹窗展示。 |

## E2E 步骤结果

| 步骤 | 结果 | 耗时 | 关键证据 |
| --- | --- | --- | --- |
| `health_api` | ✅ PASS | 52 ms | health=ok；rulesets=['coc7e', 'custom_d100', 'd100_core', 'dnd5e_srd'] |
| `legacy_login_modes` | ✅ PASS | 1903 ms | registered_email=feature-e2e-1797920353837@example.com；lobby_label=自定义 大厅 · 功能图谱验收·自定义 |
| `lobby_hub` | ✅ PASS | 856 ms | quick_match_tags=40；room_filter_tags=40 |
| `create_room_options` | ✅ PASS | 121 ms | play_modes=["饰演（角色与故事环环相扣）", "调查（角色只作调查员层次）"] |
| `investigation_room_real` | ✅ PASS | 25619 ms | room_meta=自定义 d100（新版） 2.0 · 目标 30 分钟 · 调查模式 · 等待开始；narration_count=2 |
| `roleplay_story_recommendation_real` | ✅ PASS | 34624 ms | prep_synopsis_in_chat=True；recommendation_status=200 |
| `preset_host_dm_skip_prep` | ✅ PASS | 1707 ms | story_prep_hidden=True；preset_play_mode_hidden=True |
| `roleplay_prep_modal_real` | ✅ PASS | 40346 ms | candidate_source=model；story_chat_sources=["llm_story_prep", "llm_story_prep"]；horizontal_layout=True；kp_injection_after_set_none=none |
| `ending_retain_real` | ✅ PASS | 1149 ms | room_title=E2E 调查模式 1797920353837；reenter_button=继续 |
| `items_warehouse_real` | ✅ PASS | 4698 ms | room_id=175；room_code=DIK1EV |
| `host_dm_multiplayer_gm_assist` | ✅ PASS | 34060 ms | room_id=176；second_player_registered=True |
| `ending_modal_real` | ✅ PASS | 47279 ms | room_id=177；room_code=Z8KSG4 |
| `blueprint_longform_api` | ✅ PASS | 523 ms | room_id=178；stage_count=6 |
| `react_lobby_modal` | ✅ PASS | 1732 ms | registered_email=react-feature-1797920353837@example.com |

## 如何更新

```bash
# 1) 运行真实 E2E（写入新的报告 JSON）
NODE_PATH=$(npm root -g) node scripts/platform_feature_map_e2e.cjs \
  http://127.0.0.1:8904 http://127.0.0.1:5192

# 2) 用最新报告刷新图谱（MD + HTML + state）
.venv/bin/python scripts/platform_feature_map.py update
```

新增功能时：在 `docs/architecture/feature_map.json` 增加/更新节点，复用或补充 E2E 步骤键，再执行上面两步。
