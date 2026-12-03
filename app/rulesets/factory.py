"""默认规则引擎注册表。

新增规则系统时在这里注册，并补充对应内容包即可。
"""

from __future__ import annotations

from app.application.ruleset_registry import RuleSetRegistry
from app.rulesets.coc7e.ruleset import CoC7eRuleSet
from app.rulesets.custom_d100.v1 import CustomD100V1
from app.rulesets.custom_d100.v2 import CustomD100V2
from app.rulesets.dnd5e.ruleset import DnD5eRuleSet


def default_registry() -> RuleSetRegistry:
    registry = RuleSetRegistry()

    v1 = CustomD100V1()
    v2 = CustomD100V2()
    registry.register(v1, ruleset_id="custom_d100", version="1.0")
    registry.register(v2, ruleset_id="custom_d100", version="2.0")
    registry.register(CoC7eRuleSet(), ruleset_id="coc7e", version="1.0")
    registry.register(DnD5eRuleSet(), ruleset_id="dnd5e_srd", version="5.1")

    # 重构前的 d100_core@0.1.0 旧局回放。
    registry.register_alias("d100_core", "0.1.0", "custom_d100_v1")
    return registry
