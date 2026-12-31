"""角色创建规则适配器注册表（组合根）。

按模式 slot 提供规则专属的角色创建策略；通用内核通过 SPI
`character_rules_for_slot` 获取，不直接依赖规则实现。
"""

from __future__ import annotations

from typing import Any

from app.rulesets.character_rules_base import CharacterCreationAdapter
from app.rulesets.coc7e.character_rules import CocCharacterRulesAdapter
from app.rulesets.custom_d100.character_rules import CustomCharacterRulesAdapter
from app.rulesets.dnd5e.character_rules import DndCharacterRulesAdapter

_ADAPTERS: dict[str, Any] = {
    "coc": CocCharacterRulesAdapter(),
    "dnd": DndCharacterRulesAdapter(),
    "custom": CustomCharacterRulesAdapter(),
}


def character_rules_for_slot(slot: str | None) -> Any:
    return _ADAPTERS.get(str(slot or "").strip()) or CustomCharacterRulesAdapter()
