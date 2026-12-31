# 三模式 E2E / 验收入口

| 模式 | 自动测试 | 真实模型/验收产物 |
|---|---|---|
| CoC | `tests/test_golden_coc.py`；`tests/test_coc_luck_push.py`；`tests/test_madness_runtime.py`；`tests/test_narration_validation.py`；`tests/test_coc_eval_suite.py` | `scripts/coc_eval_suite.py`（`--live` 真实模型）→ `data/golden/eval/coc_eval_suite_*.json`；`scripts/prompt_contract_acceptance.py`；`data/golden/eval/prompt_contract_acceptance_20261230.json` |
| DnD | `tests/test_golden_dnd.py::test_dnd_golden_flow`；`::test_dnd_vertical_slice_create_check_attack_state_turn` | `scripts/dnd_vertical_slice_acceptance.py` → `data/golden/eval/dnd_vertical_slice_acceptance_20261231.json`（真实 deepseek-flash 开局） |
| Custom | `tests/test_custom_declarative.py`；`tests/test_golden_custom_v2.py` | 声明式替代配置测试（数据驱动验证）+ 房间 check/effect E2E |
| 全模式回归 | `pytest -q --cov=app --cov-fail-under=85`（MySQL 随机顺序） | 最近全量结果见演进计划记录 |

CoC 评测集（黄金剧本 + 程序化自动玩家 + 红线集 + 30+ 回合状态对账）：

```bash
.venv/bin/python scripts/coc_eval_suite.py --out data/golden/eval/coc_eval_suite_20261231.json
.venv/bin/python scripts/coc_eval_suite.py --live --out data/golden/eval/coc_eval_suite_live_20261231.json
```

架构边界检查：

```bash
.venv/bin/python scripts/architecture_boundary_check.py --strict
```
