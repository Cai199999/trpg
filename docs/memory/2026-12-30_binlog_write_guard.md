# MySQL binlog 写放大治理与在线守卫脚本（2026-12-30）

> 背景：共享 MySQL（`geo-mysql`，`geo-infra` compose）开启 row-based binlog，
> `binlog_expire_logs_seconds=259200`（3 天）、`max_binlog_size=1GB`。trpg-agent 的
> 历史测试/验收高峰和后台空转写整行 JSON 导致 binlog 快速增长，存在占满宿主磁盘风险。

## 1. 定位到的写放大来源

1. **`AIPlayerWorker` 对已 closed 的 AI 发言状态反复空转写整行**
   - `trpg_coc` 房间 47/48/50 处于 `playing`，`ai_autoplay=true` 且
     `ai_autoplay_spoken.closed=true`。
   - 原逻辑每 12s 仍执行 `state["ai_autoplay_last_at"]=now` + `update_state`；
     一次事务更新 3 个房间，row binlog 每条约 199,331 字节（约 1.1MB/min，
     约 1.5GB/天），因为完整 `run_sheet_json`/`state_json` 行镜像被记录。
2. **`WorldClockWorker` 对长期无活动的历史 `playing` 房间持续 tick**
   - 每分钟对所有 `playing` 房间写 `state.changed` 并更新整行房间 JSON；
     `trpg_coc` 16 个房间多为 12 月 15~29 日遗留测试房间，`trpg_custom` 2 个为
     12 月 21 日遗留房间。
   - 另：worker `_loop` 无异常保护，14:19 一次 `Lock wait timeout exceeded`
     导致 world-clock 线程退出（`data/runtime/coc.log`）。
3. **全量 pytest / 真实验收密集写入**
   - 1200+ 用例的 MySQL 全量运行会在约 10 分钟内产生约 1GB 级 binlog 轮转；
     这是短时突发，不代表常驻服务速率。2026-12-30 当日多次全量门禁/验收与
     1GB binlog 轮转时间高度重合。

## 2. 不影响功能与推进的治理策略

- **应用侧减少无效写入（保留正常功能）**：
  - `AIPlayerWorker`：仅当 `closed` 从 false 变为 true 时持久化一次；
    `closed=true` 且同一叙事轮次直接跳过，不再写整行房间 JSON。
  - `WorldClockWorker`：新增 `WORLD_CLOCK_IDLE_TIMEOUT_SECONDS`（默认 86400s/24h），
    跳过超过阈值没有任何非 `state.changed` 事件的历史 playing 房间；活跃房间仍按
    `WORLD_CLOCK_TICK_SECONDS` 正常推进；`_loop` 捕获单轮异常并记录日志，避免线程退出。
  - 不关闭 `.env` 的 `AI_AUTOPLAY_ENABLED` / `WORLD_CLOCK_ENABLED`，正常对局功能不变。
- **共享 MySQL binlog 用在线守卫脚本管理**：
  - `scripts/binlog_guard.py`（已 `chmod +x`）：
    - `--check [--sample-seconds N]`：只读列出容器内 `/var/lib/mysql/binlog.*`、
      统计数量/总大小/宿主剩余空间/采样增长速率与预计可用时长，输出清理建议；
    - `--purge --keep-last N`：默认 dry-run，计算 `PURGE BINARY LOGS TO '<保留首个>'`
      计划（保留最新 N 个文件，默认 3）；
    - `--purge --keep-last 3 --execute`：在线执行 `PURGE BINARY LOGS`（不重启 MySQL、
      不清业务表、不断现有连接，密码只在容器内 `MYSQL_PWD` 使用且不打印）；
    - `--json` 可给监控/定时任务使用。
  - 建议在全量 pytest/真实验收前后或磁盘余量偏低时执行 `--check`；确认后由用户/运维执行
    `--execute`（按项目共享中间件规则，自动化流程不自行清理共享 MySQL）。
- **推进节奏**：同一阶段只跑必要的全量门禁；先用脚本查看余量再跑；日常开发使用
  `dev_up.py`，修复后后台空转写入为 0。

## 3. 验证结果

- 修复并重启 `dev_up` 后，`scripts/binlog_guard.py --check --sample-seconds 20`：
  binlog 26 个 / 24.32GB，宿主磁盘剩余 25.24GB，**20 秒采样增长 0.00B**
  （修复前同时长持续约 199KB/12s 的 AI 空转写入）。
- 修复后 `trpg_coc` 房间 47/48/50 与 `trpg_custom` 房间 7/9 的 `state_version` /
  `updated_at` 不再被后台空转刷新；服务 `/health` 正常（dev_up 四进程启动 PASS）。
- 自动测试：新增 `tests/test_binlog_write_guard.py` 2 项（closed 不重写、闲置世界时钟
  跳过且新活动后恢复）+ `tests/test_binlog_guard.py` 3 项（解析/保留计划/非法文件名），
  与 `test_world_clock.py`、`test_ai_player.py` 共 13 项通过。
- 脚本 dry-run：计划保留 `binlog.000091/000092/000093`，清理 23 个旧文件，预计释放
  **22.22GB**；实际 `--execute` 未由自动化执行，需用户/运维按脚本提示确认。
