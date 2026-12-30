# 测试标准 v2：随机顺序回归 + 覆盖率门禁（2026-12-29）

> 背景：测试标准 v1 已统一 MySQL `trpg_test`、rubric 失败关闭与飞轮统计口径；
> 本轮把测试工程的两个缺口落地：执行顺序随机化与覆盖率硬门槛。

## 改动

1. **依赖与配置**
   - `requirements.txt` 增加 `pytest-cov>=7.0,<8.0`、`pytest-randomly>=5.0,<6.0`；
     同时修正 MySQL 驱动注释（项目禁止 SQLite 回退）。
   - `.coveragerc`：覆盖率源为 `app`，排除 `app/static/*` 与 `app/content/*`，
     报告保留缺失行并跳过已全覆盖文件。
   - `.gitignore` 增加 `.coverage` / `coverage.xml` / `.coverage.*`。
2. **随机顺序回归**
   - `pytest-randomly` 默认启用测试顺序随机化并打印 `--randomly-seed`，
     可用该种子复现顺序；`pytest.ini` 记录此约定。
   - 本地已执行完整随机顺序 + 覆盖率回归：**1145 passed**（441.5s），无顺序依赖失败。
3. **覆盖率门禁**
   - 实测基线：`app` 行覆盖率 **86.6%**（37112 statements / 4967 missed），阈值 85% 预留约 1.6 个百分点缓冲。
   - CI 全量测试步骤改为：
     `python -m pytest -q --cov=app --cov-report=term --cov-fail-under=85`
     阈值预留约 1.6 个百分点缓冲，后续补测后可上调。
4. **契约测试**
   - 新增 `tests/test_test_standard.py` 2 项，断言依赖、`.coveragerc`、
     CI 覆盖率门禁、MySQL service、分层/飞轮/质量周期步骤存在。

## 验证

- 全随机顺序 + `--cov=app --cov-fail-under=85` 回归：**1145 passed**，总覆盖率 **86.62%**，门禁通过。
- `tests/test_test_standard.py`：2 passed。

## 尚未纳入后续（v3 候选）

- 分支覆盖率与按文件最低覆盖率阈值；
- 覆盖率报告上传/可视化；
- 真实模型基线自动刷新与阈值统计校准；
- CI 随机种子固定策略（当前每次随机、日志打印 seed 可复现）。
