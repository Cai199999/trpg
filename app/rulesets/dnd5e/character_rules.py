"""DnD 角色创建适配器（展示/基础字段规则）。"""

from __future__ import annotations

from typing import Any

from app.rulesets.character_rules_base import CharacterCreationAdapter


DND_ABILITY_LABELS = {
    "str": "力量",
    "dex": "敏捷",
    "con": "体质",
    "int": "智力",
    "wis": "感知",
    "cha": "魅力",
}


class DndCharacterRulesAdapter(CharacterCreationAdapter):
    slot = "dnd"
    default_name_base = "无名冒险者"
    default_occupation = "冒险者"
    mock_occupation_default = "冒险者"

    def first_question(self) -> str:
        return "先说说你想玩的角色：种族、职业、等级，或者一个概念（比如“半精灵游侠”）。"

    def second_question(self) -> str:
        return (
            "很好。你希望这个角色偏近战、远程，还是施法？我会据此调整属性与技能。"
        )

    def summary(self, name: str) -> str:
        return (
            f"我整理好了 {name} 的初稿：种族/职业、属性、技能熟练与背景已填入。"
            "你可以继续调整，或直接保存。"
        )

    def avatar_motif(self, accent: str) -> str:
        return (
            f'<path d="M66 26l8 8-8 8-8-8z" fill="none" '
            f'stroke="{accent}" stroke-width="2"/>'
        )

    def apply_background(self, sheet: dict[str, Any], text: str) -> None:
        if text:
            sheet["background"] = text

    def apply_occupation(
        self,
        agent: Any,
        sheet: dict[str, Any],
        occupation: str,
        template: dict[str, Any] | None,
        latest_text: str,
        text: str,
    ) -> dict[str, Any]:
        sheet.setdefault("race", "人类")
        sheet.setdefault("class", occupation)
        if not sheet.get("level"):
            sheet["level"] = 1
        if not str(sheet.get("background") or "").strip():
            sheet["background"] = latest_text[:160] or "边境来的冒险者。"
        return sheet

    def apply_role_profile(
        self,
        sheet: dict[str, Any],
        background_text: str,
        protagonist: dict[str, Any],
    ) -> dict[str, Any]:
        if not str(sheet.get("background") or "").strip():
            sheet["background"] = background_text[:240]
        return sheet

    def assign_mock_occupation(
        self, sheet: dict[str, Any], occupation: str
    ) -> None:
        sheet["occupation"] = occupation
        sheet["class"] = occupation
