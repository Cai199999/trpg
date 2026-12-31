"""角色创建展示/基础字段适配器基类（规则无关）。

规则专属的展示文案、背景结构、默认职业/姓名、技能规则由各 slot 适配器实现；
通用 CharacterAgentService / CharacterAgentRulesMixin 只调用本接口。
"""

from __future__ import annotations

import copy
import re
from typing import Any

from app.domain.character_names import DEFAULT_CHARACTER_NAMES


def infer_occupation_keywords(text: str) -> str:
    """按用户原话推断职业；新职业优先于泛“学者”。"""
    content = str(text or "")
    for word in ("女巫", "巫师"):
        if word in content:
            return word
    if "巫术" in content:
        return "巫师"
    if any(word in content for word in ("神秘学", "禁忌", "仪式", "符文")):
        return "神秘学学者"
    if "考古" in content:
        return "考古学家"
    if "摄影" in content:
        return "摄影师"
    if "潜水" in content:
        return "潜水员"
    if "牧羊" in content or "牧场" in content:
        return "牧羊人"
    if "水手" in content:
        return "水手"
    if "打手" in content:
        return "地下打手"
    if "记者" in content:
        return "记者"
    if "护士" in content:
        return "护士"
    if "医生" in content:
        return "医生"
    if "侦探" in content:
        return "侦探"
    if any(word in content for word in ("教授", "学者", "研究员", "历史学家")):
        return "学者"
    if "作家" in content or "小说家" in content:
        return "作家"
    return ""


class CharacterCreationAdapter:
    slot = ""
    default_name_base = "无名旅人"
    default_occupation = "旅人"
    mock_occupation_default = "旅人"
    placeholder_occupations: frozenset[str] = frozenset()
    overrides_model_name = False

    # ---- 展示文案 ----
    def first_question(self) -> str:
        return "先说说你想扮演谁：名字、性格，或者一句背景概念都可以。"

    def second_question(self) -> str:
        return "很好。你希望这个角色擅长调查、战斗，还是与人打交道？"

    def summary(self, name: str) -> str:
        return (
            f"我整理好了 {name} 的初稿：属性、技能与背景已填入。"
            "你可以继续调整，或直接保存。"
        )

    def describe_basic(self, sheet: dict[str, Any]) -> str:
        parts: list[str] = []
        if sheet.get("name"):
            parts.append(f"姓名：{sheet['name']}")
        if sheet.get("age"):
            parts.append(f"年龄：{sheet['age']}")
        if sheet.get("gender"):
            parts.append(f"性别：{sheet['gender']}")
        if sheet.get("occupation"):
            parts.append(f"职业：{sheet['occupation']}")
        background = sheet.get("background")
        if isinstance(background, dict):
            if background.get("personal_description"):
                parts.append(f"人物描述：{background['personal_description']}")
            if background.get("ideology"):
                parts.append(f"信念：{background['ideology']}")
        elif background:
            parts.append(f"背景：{background}")
        elif sheet.get("story"):
            parts.append(f"背景：{sheet['story']}")
        if sheet.get("secret_line"):
            parts.append(f"暗线：{sheet['secret_line']}")
        return "\n".join(parts)

    def avatar_motif(self, accent: str) -> str:
        return f'<path d="M56 30l6-6 6 6-6 6z" fill="{accent}" opacity=".9"/>'

    # ---- 姓名/职业/背景 ----
    def fallback_names(self) -> tuple[str, ...]:
        return DEFAULT_CHARACTER_NAMES

    def default_name(self, text: str) -> str:
        return self.default_name_base

    def preferred_default_name(self, seed_text: str) -> str:
        return self.default_name_base

    def match_template(
        self, agent: Any, latest_text: str, text: str
    ) -> dict[str, Any] | None:
        return None

    def should_replace_occupation(self, occupation: str, inferred: str) -> bool:
        return bool(occupation in self.placeholder_occupations and inferred)

    def apply_background(self, sheet: dict[str, Any], text: str) -> None:
        if not text:
            return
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

    def apply_role_profile(
        self,
        sheet: dict[str, Any],
        background_text: str,
        protagonist: dict[str, Any],
    ) -> dict[str, Any]:
        if not str(sheet.get("story") or "").strip():
            sheet["story"] = background_text[:240]
        return sheet

    def assign_mock_occupation(
        self, sheet: dict[str, Any], occupation: str
    ) -> None:
        sheet["occupation"] = occupation

    def suggest_secret(
        self, agent: Any, sheet: dict[str, Any], text: str
    ) -> dict[str, Any]:
        if str(sheet.get("secret_line") or "").strip():
            return sheet
        sheet["secret_line"] = "我隐瞒了一段与这件事有关的过去。"
        return sheet

    def fill_basic_fields(
        self,
        agent: Any,
        sheet: dict[str, Any],
        messages: list[dict[str, str]],
    ) -> dict[str, Any]:
        sheet = copy.deepcopy(sheet)
        user_texts = [
            str(message.get("content") or "").strip()
            for message in messages
            if message.get("role") == "user"
            and str(message.get("content") or "").strip()
        ]
        text = " ".join(user_texts).strip()
        latest_text = user_texts[-1] if user_texts else text
        name = str(sheet.get("name") or "").strip()
        if not name:
            match = re.search(r"叫([^\s，。,.!?]{1,12})", text)
            name = match.group(1) if match else ""
        if name in {"待定", "未定", "未知", "无名", "无名调查员", "TBD", "tbd"}:
            name = ""
        if not name:
            name = self.default_name(text)
        sheet["name"] = name
        occupation = str(sheet.get("occupation") or "").strip()
        template = self.match_template(agent, latest_text, text)
        explicit = infer_occupation_keywords(latest_text)
        inferred = (
            explicit
            or (str(template.get("label") or "") if template else "")
            or infer_occupation_keywords(text)
        )
        if explicit:
            occupation = explicit
        elif not occupation or self.should_replace_occupation(occupation, inferred):
            occupation = inferred or self.default_occupation
        sheet = self.apply_occupation(
            agent, sheet, occupation, template, latest_text, text
        )
        return self.suggest_secret(agent, sheet, latest_text or text)

    # ---- 技能规则（默认无专属技能体系） ----
    def skill_prompt(self) -> str:
        return ""

    def suggest_skills(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any] | None,
        text: str,
    ) -> dict[str, Any]:
        return sheet

    def skill_points_text(
        self, sheet: dict[str, Any], requirements: dict[str, Any] | None
    ) -> str:
        return ""

    def skill_warnings(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> list[str]:
        return []

    def raised_skills(self, sheet: dict[str, Any]) -> list[str]:
        return []

    def apply_custom_skill_request(
        self, sheet: dict[str, Any], text: str
    ) -> dict[str, Any]:
        return sheet
