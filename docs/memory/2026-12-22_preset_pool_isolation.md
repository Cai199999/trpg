# 预设角色池隔离与生成式故事待确认角色（2026-12-22）

## 规则

- 预设角色池只在**预设故事**中可用；生成式故事不再读取内容包预制卡，也不接受 `{"source":"pregen"}`。
  - 生成式故事显式请求预设角色时返回 `PRESET_POOL_STORY_ONLY`（422）。
  - 预设故事只能使用本故事模组角色，跨故事预生成角色返回 `CHARACTER_NOT_FOUND`。
- 每一个故事/房间拥有独立预设角色池快照：
  - `RoomService` 创建房间时通过 `build_preset_pool(pack, module.id, story_source)` 生成快照并写入
    `room.state_json["preset_character_pool"]`（deepcopy，房间之间互不影响）；
  - 生成式房间该字段固定为空数组 `[]`；
  - 大厅 `official_presets[*].pregens` 也按模组独立投影（不再共享内容包全集）。
- 生成式故事房间默认角色：
  - 人类 PR（含房主与后续加入玩家）未显式选择角色时，写入加号占位角色 `pending_placeholder_sheet()`；
  - AI PR 加入时在生成式故事默认也是加号占位角色；预设故事仍按本房间角色池顺序补位，用尽后占位；
  - 占位角色统一标签改为 `待确认角色`（`PENDING_CHARACTER_LABEL`），开局时仍由 `CHARACTER_INCOMPLETE` 拦截并提示“请完善角色”；
  - 生成式房间玩家可通过角色库/房间内新建/筹备候选角色等 `inline`/`library` 方式补全角色；
    显式预生成角色在所有入口（建房/加入/换卡/AI）均被拒绝。
- 视图安全：
  - `GameService._build_view` 对 `preset_character_pool` 做 `public_preset_pool` 投影（仅 id/name/occupation/background/avatar，不下发完整 `sheet`）；
  - `ContextService` 将 `preset_character_pool` 作为内部字段从 LLM 上下文中移除；
  - 故事 finalize 保留该字段；旧预设房间缺少字段时按房间模组临时投影，旧生成式房间返回空池。

## 关键实现

- 新增领域模块 `app/domain/preset_pool.py`（`build_preset_pool` / `public_preset_pool` / `preset_pool_ids`），已登记到
  `app/application/platform_layers.py` L2。
- 修改 `app/application/room_service.py`：
  - `_resolve_character` / `_ai_pregen_sheet` 只从房间池解析预生成角色；
  - 建房、加入、换卡、添加/修改 AI 成员、准备前校验统一使用房间池；
  - 生成式人类默认占位、显式预生成角色拒绝；
  - 预设/生成式角色注入判定改用房间池是否包含 `_pregen_id`。
- 修改 `app/application/game_service.py`（视图投影、finalize 保留、待确认标签）与
  `app/application/context_service.py`（LLM 上下文剥离角色池）。
- 修改 `app/application/lobby_service.py`：官方预设角色列表只展示本模组池。
- 前端：
  - 旧版 `app/static/app.js`：`roomPregens()` 只在预设故事读取 `state.preset_character_pool`，生成式返回空；创建生成式房间不再传 pregen；占位标签与加号头像统一。
  - React `web/src/pages/RoomPage.tsx` / `LobbyPage.tsx`：房间角色池改读房间状态；`characterChoice` 不再回退到首个预设/角色；生成式创建不传 pregen；占位标签统一。

## 验证

- 新增 `tests/test_preset_pool_isolation.py`（4 个用例）：故事池独立、跨故事拒绝、AI 只用房间池、生成式空池/默认待确认/显式预生成拒绝/补全后开局。
- 受影响测试同步改为生成式故事使用 inline 自带角色，并更新待确认标签断言。
- 全量测试：**997 passed**（`.venv/bin/pytest -q`）。
- 分层：`scripts/layers.py render` + `check` PASS（11 层 / 159 模块）。
- 前端：旧版 Vite 与 React（`tsc --noEmit && vite build`）均构建通过；服务已重启：
  - 旧版 HTML http://127.0.0.1:8904/
  - React http://127.0.0.1:5192/
- 真实模型 E2E：`scripts/platform_feature_map_e2e.cjs`（`deepseek-flash`）
  - 报告 `data/golden/eval/platform_feature_map_e2e_20261222.json`：`passed=true`，全部步骤通过；
  - `investigation_room_real` 证据：`generated_preset_pool_empty=true`、`generated_pending_default=true`、
    `host_character_created=true`，补全自有角色后正常开局并由真实模型完成行动；
  - 功能图谱已从该报告更新：`31/31 verified`（`docs/architecture/FEATURE_MAP.md` / `feature_map.html` / `feature_map_state.json`）。
