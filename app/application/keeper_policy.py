"""兼容出口：保留旧 import 路径；实现位于 NPC 通用域与 CoC 适配层。"""

from __future__ import annotations

from app.domain.npc_trust import (  # noqa: F401
    TRUST_LABELS,
    all_behavior_flag_names,
    behavior_flag_names,
    behavior_for_trust,
    knowledge_for_trust,
    trust_label,
)
from app.rulesets.coc7e.keeper_policy import (  # noqa: F401
    COC_RULESET_IDS,
    FAILURE_PRESSURE_LABELS,
    KEEPER_CONTRACT_ID,
    KEEPER_PRINCIPLES,
    apply_failure_forward,
    failure_forward_clock_minutes,
    keeper_contract,
)
