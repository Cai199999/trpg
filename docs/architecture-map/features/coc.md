# 模式 Feature：CoC（coc7e）

- 规则引擎：`app/rulesets/coc7e/ruleset.py`（技能/属性/SAN/幸运/推骰/战斗/急救等）
- 专属领域：`app/domain/coc_skills.py`、`coc_intents.py`、`coc_madness.py`、
  `app/application/keeper_policy.py`、`madness_service.py`、`kp_ooc_service.py`、
  `kp_assist_quality_service.py`
- 工具处理器：`app/rulesets/coc7e/combat_tools.py`、`npc_tools.py`、`tool_hooks.py`
- 角色创建适配器：`app/rulesets/coc7e/character_rules.py` +
  `CharacterFormAdapter` CoC 实现
- 内容包：`app/content/packs/core_coc7e/`
- 专属指标/评测：SAN 触发、推骰/幸运、keeper 失败前进、KP 辅助 rubric
  （`app/domain/kp_assist_rubric.py`、`app/application/flywheel_service.py`）
- E2E 入口：`tests/test_golden_coc.py`、`tests/test_coc_luck_push.py` 等（见 `../e2e.md`）
- 能力边界卡 + 评测集：`coc-capability-card.md`（`app/rulesets/coc7e/capability_card.json`、
  `eval_data.json`、`eval_suite.py`、`scripts/coc_eval_suite.py`）
- 状态/记忆对账：共享 `app/application/memory_reconciliation_service.py`（逐回合接入 CoC 评测，
  校验分层故事记忆/LLM 摘要安全与证据/legacy 摘要/RAG 引用/终局归档）
