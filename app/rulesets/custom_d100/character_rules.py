"""自定义 d100 角色创建适配器（展示/基础字段规则）。"""

from __future__ import annotations

from typing import Any

from app.rulesets.character_rules_base import CharacterCreationAdapter


class CustomCharacterRulesAdapter(CharacterCreationAdapter):
    slot = "custom"
    default_name_base = "无名旅人"
    default_occupation = "旅人"
    mock_occupation_default = "旅人"

    def first_question(self) -> str:
        return "先说说你想扮演谁：名字、性格，或者一句背景概念都可以。"

    def second_question(self) -> str:
        return "很好。你希望这个角色擅长调查、战斗，还是与人打交道？"

    def apply_background(self, sheet: dict[str, Any], text: str) -> None:
        if text:
            sheet["story"] = text

    def apply_occupation(
        self,
        agent: Any,
        sheet: dict[str, Any],
        occupation: str,
        template: dict[str, Any] | None,
        latest_text: str,
        text: str,
    ) -> dict[str, Any]:
        sheet["occupation"] = occupation
        if not str(sheet.get("story") or "").strip():
            sheet["story"] = latest_text[:160] or "一个带着秘密的旅人。"
        return sheet
