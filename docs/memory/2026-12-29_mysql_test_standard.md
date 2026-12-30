# 测试标准落地：全量 MySQL 测试库（2026-12-29）

> 目标：推进测试标准时不允许使用 SQLite；测试与验证统一走到专用 MySQL 测试库 `trpg_test`。

## 改动

1. `tests/conftest.py`
   - 强制读取 `MYSQL_TEST_URL`（环境或 `.env`），不存在或不是 `mysql` 直接报错；
   - 设 `DATABASE_URL` 与 `MYSQL_TEST_URL` 一致，删除 SQLite 测试库文件逻辑；
   - 会话级 fixture 重建测试库结构（drop metadata + alembic_version 后 `init_db()` 到 head）；
   - 每用例前清空全部业务表，保留 `ruleset`/`ruleset_version` 种子表；
   - 默认关闭异步标题 Agent。
2. MySQL 兼容修复
   - 迁移 `0038_widen_identity_fields` 与模型同步：`profile.slot/family`、
     `character.status`、`item_instance.visibility` 加宽；
   - `prune_owned_rooms` 改为只查 `Room.id` 排序，避免 JSON 大行排序内存溢出；
   - `AgentJob` 与 `NarrativeQualityJob` 入队时间截断到秒，避免 MySQL DATETIME(0) 进位导致
     `available_at` 在未来、任务不被认领。
3. 测试自包含
   - 叙事质量 summary / 校准导出 / 活跃经验上下文用例自行创建评测与经验数据；
   - 反馈聚合按 id 排序；任务重试用例显式回拨 `available_at`。
4. CI
   - `.github/workflows/ci.yml` 增加 MySQL 8 service（`trpg_test`）及
     `MYSQL_TEST_URL`/`DATABASE_URL` 环境变量；
   - 浏览器冒烟与全量测试均连接 MySQL。

## 验证

- 全量测试在 MySQL `trpg_test` 上 **1127 passed**（约 5 分 09 秒），无 SQLite 回退；
- `scripts/layers.py check` PASS（11 层 / 185 模块）；
- 本机 dev_up 服务使用 MySQL 业务库并完成迁移。

## 补充：验收脚本与运行时统一 MySQL（2026-12-29）

- 新增 `scripts/acceptance_db.py`：统一从 `MYSQL_TEST_URL`（环境或 `.env`）取测试库，
  重建结构前校验必须指向 `trpg_test`，禁止任何 SQLite 回退；
- `app/config.py`：`DATABASE_URL` 不再默认 SQLite，缺失时由 `TRPG_MYSQL_BASE` 派生；
  运行时遇到 SQLite 连接串直接拒绝；`dev_up.py` / `run_house.py` 移除 SQLite 启动回退；
- `app/infrastructure/db/session.py` 移除 SQLite 引擎分支；`migrations/env.py` 仅允许 MySQL，
  并在迁移前自动创建 `VARCHAR(255)` 的 `alembic_version`；
- 验收/基线/探测脚本全部改为 MySQL `trpg_test`：故事链路、分支、E2E、飞轮基线、
  四档故事基线、Agent 基线、CoC 冒烟/双人、标题 Agent、道具生命周期、游玩模式、
  KP OOC/Assist、准备阶段推荐、世界回应探针、配对复测、P0 修订、新故事验收等；
- 只读分析脚本（`eval_progress.py`、`intent_clusters.py`、`prompt_budget.py`）改为
  SQLAlchemy 读取 MySQL；`paired_retest.py` 改用应用 `db_session`；
  `layers.py status` 从 MySQL 业务库读取量化指标；
- 迁移测试 `tests/test_migrations.py` 改在 `trpg_test` 上执行（空库升降级、老库回填、
  列宽检查），不再创建 SQLite 临时库；移除 SQLite 默认值分支测试；
- `agent_flywheel_baseline.py` / `story_tier_baseline.py` / `paired_retest.py` 生成式故事
  改用内联角色卡（生成式故事不再允许预设角色池），AI 同伴走角色 Agent 自动创建。

### 验证（2026-12-29）

- `tests/test_migrations.py`：3 passed（MySQL `trpg_test`）；
- `coc_smoke.py`、`coc_two_player.py`、`eval_e2e.py --mock`、`item_lifecycle_tracking.py`、
  `world_response_probe.py --mock`、`story_tier_baseline.py --allow-mock`、
  `agent_flywheel_baseline.py --allow-mock` 链路在 MySQL 跑通；
- 真实模型 `deepseek-flash`：`story_chain_acceptance.py` `passed=true`（12/12），
  `fork_branch_acceptance.py` `passed=true`（11/11）；
- `scripts/layers.py check` PASS（11 层 / 185 模块）；
- 全量测试在 MySQL `trpg_test` 上 **1126 passed**（6 分 44 秒），测试与脚本中不再有 SQLite 运行时引用；
- 本机 dev_up 重启后 portal `/health` 200，四进程运行在 MySQL 业务库。
