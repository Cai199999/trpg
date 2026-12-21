# 故事 Agent 拆分阶段 4 验收（2026-12-21）

> 承接 `docs/memory/2026-12-17_followup_evolution_plan_v6_and_handoff.md` 优先级 2：
> 反馈目标迁移、拆分飞轮默认报表与 CI 分飞轮决策、基线刷新工具元数据完善。

## 一、本次改动

### 1. 反馈目标迁移到 `agent:host_agent`（保留 `kp_agent` 别名）
- `app/domain/agent_feedback.py`：
  - 反馈主体注册：`host_agent / story_agent / kp_agent / ai_player_agent / character_agent`；
  - `normalize_feedback_agent_type`：旧 `kp_agent` 归一为 `host_agent` 兼容别名；
  - `agent_type_from_target_id`：解析 `agent:<type>:<message_id>`。
- `app/application/analytics_service.py`：写入前归一 `kp_agent -> host_agent`，`target_id` 落 `agent:host_agent:*`；非法类型仍 422。
- `app/application/game_service.py`：`submit_agent_message_feedback` 默认 `agent_type="host_agent"`。
- `app/api/schemas.py` / `app/api/routes.py`：API 默认 `host_agent`，接受 `story_agent` 与旧 `kp_agent` 别名。
- `app/static/app.js`：
  - 对局主持消息（narration/gm/hint）反馈改投 `host_agent`；
  - 故事筹备助手反馈改投 `story_agent`；
  - 人类 KP 辅助面板保留 `kp_agent`（服务端兼容别名归一）。
- `app/domain/story_flywheel.py`：
  - `summarize_agent_feedback` 按规范主体统计；读取 `agent:kp_agent:*` 历史行时归入 `host_agent`；
  - `by_agent["kp_agent"]` 保留为 `host_agent` 只读别名视图（`alias_of=host_agent`）；
  - 新增 `canonical_by_agent` 供跨房间聚合，避免别名镜像重复计数；
  - `summarize_agent_flywheels` 增加 `story_agent` / `host_agent` 的 feedback 字段。
- `app/application/flywheel_service.py`：聚合使用 `canonical_by_agent`，同步 `host_agent` 原因标签到 `kp_agent` 别名。
- `app/application/dataset_export_service.py`：导出 `agent_type` 为规范主体，并保留 `source_agent_type` 原始存储名。

### 2. 报表默认展示拆分飞轮
- `flywheel_service.report_markdown` 顶部固定输出 **“拆分飞轮（默认展示：故事生成 Agent / 对局主持 Agent）”**：
  - 不再依赖 summary 是否含 `flywheel_split`，缺失时即时由 `split_flywheel_metrics` 计算；
  - 展示两侧分数、硬门槛、关键指标与反馈有帮助率（含旧 `kp_agent` 别名）；
  - 旧四档综合指标保留为历史兼容视图。

### 3. CI 分飞轮输出
- `scripts/flywheel_ci.py` 新增 `split_flywheels`：
  - `story_agent` / `host_agent` 分别输出 `decision`、`recommendation`、`rollback_recommended`、`hard_pass`、`issues`。

### 4. 拆分基线刷新工具
- `scripts/story_agent_split_baseline.py`：
  - 派生基线时通过 `experiment_metadata` 记录生成侧与主持侧模型/提示词版本及来源；
  - 输出前按 `agent_promotion_decision` 分别比较现有基线，`promote` 才覆盖，否则写 `*_rejected.json` 并返回非零。
- 说明：`agent_story.json` / `agent_host.json` 的**全量新真实房间刷新**仍需按四档完整跑完新房间（旧 `v4_story_*` 保留为历史归档）；本次已完成工具、元数据与干跑校验，未用短局房间替代正式基线。

## 二、回归验证

- 受影响反馈/飞轮测试：33 passed；
- 新增测试覆盖：默认 `host_agent` 写入、旧 `kp_agent` 兼容别名读取、`story_agent` 反馈、默认拆分报表、CI `split_flywheels`、拆分基线元数据；
- 全量测试：**955 passed**（`.venv/bin/pytest -q`，2:35）；
- 分层检查：**PASS**（11 层 / 150 app 模块 / 0 未归属）；
- 飞轮 CI：`scripts/flywheel_ci.py` 通过，`split_flywheels` 输出 `story_agent` / `host_agent` 均 `promote`。

## 三、真实模型验收（`deepseek-flash`）

产物：`data/golden/eval/story_agent_stage4_acceptance_20261221.json`

- 新生成故事房间 `room_id=100`（custom_d100，真实模型生成 + 开局 + 一回合行动）：
  - 开局与行动叙事正常，GM 兑现线索（绳索新解重系、潮位干泥线、衣物碎布），无错误；
  - 默认提交主持反馈：`agent_type=host_agent`，`target_id=agent:host_agent:1123`；
  - 旧客户端 `kp_agent` 提交：落库归一为 `agent:host_agent:legacy-kp-alias-1`；
  - 反馈汇总：`host_agent.total=2`、`helpful_rate=1.0`；`kp_agent` 兼容别名视图 `alias_of=host_agent`、`total=2`；`canonical_by_agent.host_agent.total=2`；
  - 拆分飞轮：故事生成分 `0.84`（硬门槛 True）、对局主持分 `0.62`（硬门槛 True）；
  - Markdown 报告默认包含“拆分飞轮”小节与主持反馈有帮助率；`passed=true`。

## 四、后续

- 在可接受的真实模型运行窗口内，用四档新房间报告运行 `story_agent_split_baseline.py` 刷新两条拆分基线（工具已支持分飞轮 promote/reject/rollback）；
- 优先级 3：CoC 模组库扩充；优先级 4：共享 Redis 实连（需授权）。

## 五、完整 8 间新真实房间复测与基线处理（2026-12-21 追加）

- 首次并行四档运行 6/8 成功（45/60 各 1 间上游 402 额度不足）；额度恢复后补跑 2 间成功，完整 8 间（30×3、45×2、60×2、long×1，均为 `deepseek-flash` 真实模型）。
- 对比旧拆分基线（详见 `docs/memory/2026-12-21_story_4_fresh_compare.md` 与 `data/golden/eval/stage4_fresh_compare_20261221.json`）：
  - 故事生成 Agent：0.853 → **0.872**，硬门槛通过无回归 → `promote`，已刷新 `data/golden/flywheel/agent_story.json`（`baseline_origin=refreshed_from_fresh_real_rooms`）；
  - 对局主持 Agent：0.965 → **0.943**，核心线索获取率 0.724 → 0.657（超阈值）、矛盾检出 1 → 3（超阈值）→ `reject / rollback`，未覆盖旧 `agent_host.json`，候选保存为 `data/golden/eval/agent_host_rejected_20261221.json`。
- `story_agent_split_baseline.py` 修复相对输入路径解析并区分基线来源（派生旧四档 / 刷新新真实房间）。
- 相关回归：29 passed；`flywheel_ci.py` 通过（两条基线均 promote）。
