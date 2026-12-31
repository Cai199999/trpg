"""CharacterAgentService 切片：规则驱动的角色卡生成与校验。

从 character_agent_service.py 抽离的确定性角色卡规则：属性分配、技能建议/加点、
基础字段填充、最低要求/警告与结果摘要，供 Mock 与模型输出后处理共同复用。
"""

from __future__ import annotations

import copy
import hashlib
import re
from typing import Any

from app.domain.rulesets.spi import character_rules_for_slot
from app.rulesets.character_rules_base import infer_occupation_keywords


class CharacterAgentRulesMixin:
    def _room_result(
        self,
        reply: str,
        sheet: dict[str, Any],
        ready: bool,
        form_data: dict[str, Any],
        requirements: dict[str, Any] | None,
        *,
        slot: str = "",
    ) -> dict[str, Any]:
        if not requirements:
            return self._result(reply, sheet, ready, form_data)
        points = self.character_service.attribute_points(sheet, requirements)
        warnings = self._room_warnings(sheet, requirements, points, slot=slot)
        return self._result(
            reply,
            sheet,
            ready,
            form_data,
            warnings=warnings,
            points=points,
            requirements=requirements,
        )

    def _attribute_cost(self, value: int, requirements: dict[str, Any]) -> int:
        cost_map = requirements.get("cost_map")
        if cost_map:
            return int(cost_map.get(str(value), value))
        return int(value)

    def _apply_attribute_plan(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any],
        text: str,
    ) -> dict[str, Any]:
        """按职业倾向在最低值之上分配追加点数。"""
        path = requirements["attribute_path"]
        minimums = {key: int(value) for key, value in requirements["minimums"].items()}
        maximums = {key: int(value) for key, value in requirements["maximums"].items()}
        keys = list(minimums)
        lowered = text or ""
        if any(word in lowered for word in ("打手", "战士", "力量", "格斗", "保镖")):
            primary, secondary = "str", "con"
        elif any(word in lowered for word in ("考古", "学者", "研究", "档案")):
            primary, secondary = "int", "edu"
        elif any(word in lowered for word in ("潜水", "水下", "搜救")):
            primary, secondary = "con", "dex"
        elif any(word in lowered for word in ("记者", "调查", "侦探")):
            primary, secondary = "int", "dex"
        elif any(word in lowered for word in ("医生", "护士", "急救")):
            primary, secondary = ("int", "edu" if "edu" in minimums else "wis")
        elif any(word in lowered for word in ("盗", "潜行", "敏捷", "游侠", "弓")):
            primary, secondary = "dex", "int"
        elif any(word in lowered for word in ("领袖", "社交", "谈判", "魅力")):
            primary, secondary = "cha", "int"
        else:
            primary, secondary = keys[0], keys[min(1, len(keys) - 1)]
        if primary not in minimums:
            primary = keys[0]
        if secondary not in minimums:
            secondary = keys[min(1, len(keys) - 1)]
        order = [primary, secondary] + [
            key for key in keys if key not in {primary, secondary}
        ]
        values = dict(minimums)
        total = int(requirements.get("points_total") or 0)
        remaining = total
        weights = {primary: 0.45, secondary: 0.25}
        for key in order:
            budget = int(total * weights.get(key, 0.3 / max(len(order) - 2, 1)))
            spent = 0
            while values[key] < maximums.get(key, values[key]):
                delta = self._attribute_cost(
                    values[key] + 1, requirements
                ) - self._attribute_cost(values[key], requirements)
                if delta <= 0 or spent + delta > budget or delta > remaining:
                    break
                values[key] += 1
                spent += delta
                remaining -= delta
        # 剩余点数按顺序继续加，保证不超预算。
        changed = True
        while remaining > 0 and changed:
            changed = False
            for key in order:
                if values[key] >= maximums.get(key, values[key]):
                    continue
                delta = self._attribute_cost(
                    values[key] + 1, requirements
                ) - self._attribute_cost(values[key], requirements)
                if delta <= 0 or delta > remaining:
                    continue
                values[key] += 1
                remaining -= delta
                changed = True
        sheet[path] = values
        return sheet

    @classmethod
    def _reset_concept_fields(
        cls, sheet: dict[str, Any], messages: list[dict[str, str]]
    ) -> dict[str, Any]:
        """用户明确换了职业时，丢弃旧稿的背景/信念/暗线，避免套用上一个模板。"""
        latest = cls._latest_user_text(messages)
        explicit = infer_occupation_keywords(latest)
        current = str(sheet.get("occupation") or "").strip()
        if not explicit or explicit == current:
            return sheet
        result = copy.deepcopy(sheet)
        result["background"] = {}
        result["secret_line"] = ""
        return result


    def _fill_basic_fields(
        self,
        sheet: dict[str, Any],
        slot: str,
        messages: list[dict[str, str]],
    ) -> dict[str, Any]:
        """补全姓名、年龄、职业、背景、信念与暗线；具体规则由模式适配器实现。"""
        rules = character_rules_for_slot(slot)
        return rules.fill_basic_fields(self, sheet, messages)

    def _describe_basic(self, sheet: dict[str, Any], slot: str) -> str:
        rules = character_rules_for_slot(slot)
        return rules.describe_basic(sheet)

    def _fit_room_points(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """把 LLM 给出的超支属性自动压回 points_total 以内。"""
        path = requirements["attribute_path"]
        minimums = {key: int(value) for key, value in requirements["minimums"].items()}
        maximums = {key: int(value) for key, value in requirements["maximums"].items()}
        values = dict(sheet.get(path) or {})
        changed = False
        for key, minimum in minimums.items():
            value = int(values.get(key, minimum))
            clipped = max(minimum, min(maximums.get(key, value), value))
            if clipped != value:
                values[key] = clipped
                changed = True
            else:
                values[key] = value
        guard = 0
        while guard < 1000:
            points = self.character_service.attribute_points(
                {path: values}, requirements
            )
            if points["remaining"] >= 0:
                break
            candidates = [key for key in values if values[key] > minimums.get(key, 0)]
            if not candidates:
                break
            key = max(
                candidates,
                key=lambda item: values[item] - minimums.get(item, 0),
            )
            values[key] -= 1
            changed = True
            guard += 1
        sheet[path] = values
        return sheet, changed








    def _suggest_secret(
        self, sheet: dict[str, Any], text: str, slot: str = ""
    ) -> None:
        rules = character_rules_for_slot(slot)
        rules.suggest_secret(self, sheet, text)

    def _enforce_room_minimums(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> dict[str, Any]:
        sheet = copy.deepcopy(sheet)
        path = requirements["attribute_path"]
        attributes = dict(sheet.get(path) or {})
        for key, minimum in requirements["minimums"].items():
            try:
                value = int(attributes.get(key, minimum))
            except (TypeError, ValueError):
                value = int(minimum)
            attributes[key] = max(value, int(minimum))
        sheet[path] = attributes
        return sheet

    def _room_warnings(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any],
        points: dict[str, int],
        *,
        slot: str = "",
    ) -> list[str]:
        warnings: list[str] = []
        if not str(sheet.get("name", "")).strip():
            warnings.append("还需要一个角色名")
        if points["remaining"] < 0:
            warnings.append(f"属性点超出 {-points['remaining']} 点，需要调低")
        path = requirements["attribute_path"]
        attributes = sheet.get(path) or {}
        for key, maximum in requirements["maximums"].items():
            try:
                value = int(attributes.get(key, 0))
            except (TypeError, ValueError):
                continue
            if value > int(maximum):
                warnings.append(f"{key} 超过上限 {maximum}")
        rules = character_rules_for_slot(slot)
        if rules is not None:
            warnings.extend(rules.skill_warnings(sheet, requirements))
        return warnings

    def _first_question(self, slot: str) -> str:
        return character_rules_for_slot(slot).first_question()

    def _second_question(self, slot: str) -> str:
        return character_rules_for_slot(slot).second_question()

    def _apply_background(self, slot: str, sheet: dict[str, Any], text: str) -> None:
        character_rules_for_slot(slot).apply_background(sheet, text)

    def _summary(self, slot: str, sheet: dict[str, Any]) -> str:
        return character_rules_for_slot(slot).summary(sheet.get("name", "这个角色"))

    def _result(
        self,
        reply: str,
        sheet: dict[str, Any],
        ready: bool,
        form_data: dict[str, Any],
        *,
        warnings: list[str] | None = None,
        points: dict[str, int] | None = None,
        requirements: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "agent": "character_agent",
            "reply": reply,
            "sheet": sheet,
            "ready": ready,
            "ruleset": form_data["ruleset"],
            "warnings": warnings or [],
            "points": points,
            "requirements": requirements,
        }

