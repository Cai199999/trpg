"""CoC 角色创建规则适配器（角色技能预算/职业点/自定义技能/技能提示）。

归属：CoC 专属实现。通用 CharacterAgentService / CharacterAgentRulesMixin 通过
`app.rulesets.character_adapters` + SPI `character_rules_for_slot` 调用，不在内核硬编码技能规则。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from app.application.character_template_service import BUILTIN_TEMPLATE_BELIEFS
from app.domain.character_names import DEFAULT_CHARACTER_NAMES
from app.rulesets.character_rules_base import CharacterCreationAdapter
from app.domain.coc_skills import (
    COC_SKILL_IDS,
    COC_SKILL_LABELS,
    LOCKED_SKILLS,
    resolve_occupation,
    skill_budget,
    skill_spending,
)


COC_CHARACTERISTIC_LABELS = {
    "str": "力量",
    "con": "体质",
    "siz": "体型",
    "dex": "敏捷",
    "app": "外貌",
    "int": "智力",
    "pow": "意志",
    "edu": "教育",
}


class CocCharacterRulesAdapter(CharacterCreationAdapter):
    slot = "coc"
    default_name_base = "无名调查员"
    default_occupation = "调查员"
    mock_occupation_default = "调查者"
    placeholder_occupations = frozenset({"调查员", "地方记者"})
    overrides_model_name = True

    def first_question(self) -> str:
        return "先说说你想扮演什么人：职业、性格，或者一句人物概念都可以。"

    def second_question(self) -> str:
        return "很好。你更偏向调查、战斗，还是社交？我会据此调整技能和背景。"

    def summary(self, name: str) -> str:
        return (
            f"我整理好了 {name} 的初稿：属性、技能与背景已经填入右侧表单。"
            "你可以继续告诉我想调整的地方，或直接保存。"
        )

    def avatar_motif(self, accent: str) -> str:
        return (
            f'<circle cx="62" cy="30" r="12" fill="none" '
            f'stroke="{accent}" stroke-width="2"/>'
        )

    def default_name(self, text: str) -> str:
        seed = hashlib.sha256((text or "默认").encode("utf-8")).digest()
        return DEFAULT_CHARACTER_NAMES[seed[0] % len(DEFAULT_CHARACTER_NAMES)]

    def preferred_default_name(self, seed_text: str) -> str:
        digest = hashlib.sha256(seed_text.encode("utf-8")).digest()
        return DEFAULT_CHARACTER_NAMES[digest[0] % len(DEFAULT_CHARACTER_NAMES)]

    def match_template(
        self, agent: Any, latest_text: str, text: str
    ) -> dict[str, Any] | None:
        return agent.templates.match(latest_text) or agent.templates.match(text)

    def apply_background(self, sheet: dict[str, Any], text: str) -> None:
        if not text:
            return
        background = sheet.setdefault("background", {})
        if isinstance(background, dict):
            background["personal_description"] = text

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
        if not sheet.get("age"):
            sheet["age"] = 30
        background = sheet.get("background")
        if not isinstance(background, dict):
            background = {
                "personal_description": str(background or ""),
                "ideology": "",
            }
        if not str(background.get("personal_description") or "").strip():
            background["personal_description"] = (
                latest_text[:160] or "一个带着秘密来到此地的人。"
            )
        current_belief = str(background.get("ideology") or "").strip()
        custom_belief = ""
        if template and str(template.get("source") or "") != "builtin":
            custom_belief = str(template.get("belief") or "").strip()
        if custom_belief and (
            not current_belief or current_belief in BUILTIN_TEMPLATE_BELIEFS
        ):
            background["ideology"] = custom_belief
        elif current_belief in BUILTIN_TEMPLATE_BELIEFS:
            background["ideology"] = ""
        background.setdefault("ideology", "")
        sheet["background"] = background
        return self.apply_custom_skill_request(sheet, latest_text or text)

    def apply_role_profile(
        self,
        sheet: dict[str, Any],
        background_text: str,
        protagonist: dict[str, Any],
    ) -> dict[str, Any]:
        background = sheet.get("background")
        if not isinstance(background, dict):
            background = {"personal_description": "", "ideology": ""}
        if not str(background.get("personal_description") or "").strip():
            background["personal_description"] = background_text[:240]
        if not str(background.get("ideology") or "").strip():
            background["ideology"] = str(protagonist.get("belief") or "")[:120]
        sheet["background"] = background
        hooks = protagonist.get("hooks") if isinstance(protagonist.get("hooks"), dict) else {}
        for key in ("important_person", "meaningful_place", "precious_item"):
            value = str(hooks.get(key) or "").strip()
            if value and not str(sheet.get(key) or "").strip():
                sheet[key] = value
        return sheet

    def suggest_secret(
        self, agent: Any, sheet: dict[str, Any], text: str
    ) -> dict[str, Any]:
        if str(sheet.get("secret_line") or "").strip():
            return sheet
        template = agent.templates.match(text)
        sheet["secret_line"] = (
            str(template.get("secret_line") or "")
            if template
            else "我隐瞒了一段与这件事有关的过去。"
        )
        return sheet

    def _skill_focus(self, text: str) -> str:
        lowered = text or ""
        # 神秘学/禁忌知识优先于泛“学者”，避免被调查模板吃掉。
        if any(
            word in lowered
            for word in (
                "神秘学",
                "神秘",
                "禁忌",
                "仪式",
                "符文",
                "咒文",
                "古神",
                "女巫",
                "巫师",
                "巫术",
                "occult",
            )
        ):
            return "occult"
        if any(word in lowered for word in ("考古", "遗迹", "古物", "历史", "文献")):
            return "archaeology"
        if any(word in lowered for word in ("摄影", "照片", "拍照")):
            return "photography"
        if any(word in lowered for word in ("潜水", "水下", "搜救")):
            return "diving"
        if any(
            word in lowered
            for word in ("牧羊", "牧场", "羊群", "动物", "野外", "生存", "猎人")
        ):
            return "outdoors"
        if any(
            word in lowered
            for word in ("战斗", "打手", "保镖", "枪", "格斗", "剑", "兵")
        ):
            return "combat"
        if any(word in lowered for word in ("潜行", "盗", "小偷", "犯罪")):
            return "stealth"
        if any(
            word in lowered
            for word in ("社交", "说服", "谈判", "魅惑", "话术", "医生", "护士")
        ):
            return "social"
        return "investigation"

    def _skill_priority(self, focus: str) -> list[str]:
        priorities = {
            "combat": [
                "fighting_brawl",
                "dodge",
                "firearms_handgun",
                "firearms_rifle_shotgun",
                "first_aid",
                "stealth",
                "spot_hidden",
                "listen",
            ],
            "stealth": [
                "stealth",
                "locksmith",
                "sleight_of_hand",
                "disguise",
                "spot_hidden",
                "listen",
                "dodge",
                "drive_auto",
            ],
            "social": [
                "persuade",
                "charm",
                "fast_talk",
                "psychology",
                "intimidate",
                "listen",
                "spot_hidden",
                "library_use",
            ],
            "investigation": [
                "spot_hidden",
                "library_use",
                "psychology",
                "listen",
                "occult",
                "photography",
                "history",
                "persuade",
            ],
            "archaeology": [
                "archaeology",
                "history",
                "library_use",
                "spot_hidden",
                "occult",
                "language_other",
            ],
            "photography": [
                "photography",
                "spot_hidden",
                "stealth",
                "psychology",
                "library_use",
            ],
            "diving": [
                "swim",
                "spot_hidden",
                "first_aid",
                "mechanical_repair",
                "stealth",
            ],
            "occult": [
                "occult",
                "library_use",
                "history",
                "language_other",
                "anthropology",
                "spot_hidden",
                "psychology",
            ],
            "outdoors": [
                "natural_world",
                "survival",
                "track",
                "listen",
                "spot_hidden",
                "navigate",
                "first_aid",
                "climb",
            ],
        }
        ordered = list(priorities.get(focus, priorities["investigation"]))
        for skill_id in COC_SKILL_IDS:
            if skill_id not in ordered and skill_id not in LOCKED_SKILLS:
                ordered.append(skill_id)
        return ordered

    def _add_skill_points(
        self,
        skills: dict[str, int],
        bases: dict[str, int],
        ordered: list[str],
        budget: int,
        *,
        cap: int = 80,
    ) -> int:
        """在给定技能上平均加点，返回实际花费点数。"""
        if budget <= 0:
            return 0
        candidates = [
            skill_id
            for skill_id in ordered
            if skill_id not in LOCKED_SKILLS and int(bases.get(skill_id, 0)) < cap
        ]
        # 每次只给角色 2~3 项有特点的技能，避免摊成“样样 1 点”。
        candidates = candidates[:3]
        spent = 0
        while budget > 0 and candidates:
            progressed = False
            for skill_id in candidates:
                if budget <= 0:
                    break
                current = int(skills.get(skill_id, bases.get(skill_id, 0)))
                if current >= cap:
                    continue
                skills[skill_id] = current + 1
                budget -= 1
                spent += 1
                progressed = True
            if not progressed:
                break
        return spent

    def suggest_skills(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any],
        text: str,
    ) -> dict[str, Any]:
        """按职业、职业点/兴趣点预算和玩家描述，给出可保存的技能分配。"""
        characteristics = dict(sheet.get("characteristics") or {})
        occupation_text = str(sheet.get("occupation") or "")
        budget = skill_budget(characteristics, occupation_text)
        bases = budget["bases"]
        incoming = dict(sheet.get("skills") or {})
        skills = {skill_id: int(bases.get(skill_id, 0)) for skill_id in COC_SKILL_IDS}
        # 保留玩家/模型新增的自定义技能；基础值按 0 计，占用兴趣点。
        custom_ids = [
            str(skill_id) for skill_id in incoming if str(skill_id) not in COC_SKILL_IDS
        ]
        for skill_id in custom_ids:
            try:
                value = max(0, min(99, int(incoming[skill_id])))
            except (TypeError, ValueError):
                value = 0
            # 新加的自定义技能默认 1；全部投入占用兴趣点。
            skills[skill_id] = value or 1
        labels = dict(sheet.get("skill_labels") or {})
        for skill_id in custom_ids:
            labels.setdefault(skill_id, skill_id)
        # 自定义技能名与标准技能重名时，合并到标准技能，避免摄影/摄影重复。
        for skill_id in list(custom_ids):
            label = str(labels.get(skill_id) or "")
            standard = next(
                (
                    standard_id
                    for standard_id, standard_label in COC_SKILL_LABELS.items()
                    if standard_label == label
                ),
                None,
            )
            if standard is None:
                continue
            skills[standard] = max(
                int(skills.get(standard, bases.get(standard, 0))),
                int(skills.get(skill_id, 1)),
            )
            skills.pop(skill_id, None)
            labels.pop(skill_id, None)
            custom_ids.remove(skill_id)
        # 只保留最多 1 项自建技能，避免模型额外添加导致签名技能超过 3。
        for extra in list(custom_ids[1:]):
            skills.pop(extra, None)
            labels.pop(extra, None)
            custom_ids.remove(extra)
        custom_spent = sum(skills[skill_id] for skill_id in custom_ids)
        occupation = resolve_occupation(occupation_text)
        occupation_skills = [
            skill_id
            for skill_id in occupation["skills"]
            if skill_id in skills and skill_id not in LOCKED_SKILLS
        ]
        focus = self._skill_focus(text)
        ordered = self._skill_priority(focus)
        # 自建技能保持默认 1；它占用一个签名技能名额，但不再分配标准点。
        signature_limit = max(0, 3 - min(1, len(custom_ids)))
        # 优先把签名技能落在职业技能上：否则职业点会被闲置，
        # 回复里出现“职业点 70/260”这种明显没按预算分配的结果。
        signature = [
            skill_id
            for skill_id in ordered
            if skill_id in occupation_skills and skill_id not in custom_ids
        ][:signature_limit]
        if len(signature) < signature_limit:
            signature += [
                skill_id
                for skill_id in ordered
                if skill_id not in LOCKED_SKILLS
                and skill_id not in custom_ids
                and skill_id not in signature
            ][: signature_limit - len(signature)]
        occupation_ordered = [
            skill_id for skill_id in signature if skill_id in occupation_skills
        ]

        occupation_budget = int(budget["occupation_points"])
        # 信用评级不自动分配：它是可选的职业资源，不计入 2-3 项签名技能。
        self._add_skill_points(
            skills,
            bases,
            occupation_ordered,
            int(occupation_budget * 0.85),
            cap=80,
        )

        personal_budget = max(0, int(budget["personal_points"]) - custom_spent)
        # 兴趣点优先投到非职业技能，避免出现“职业点 204/190”的展示歧义；
        # 若兴趣点还有剩余，再允许补到职业技能（CoC 规则允许）。
        personal_ordered = list(signature)
        self._add_skill_points(
            skills,
            bases,
            personal_ordered,
            int(personal_budget * 0.9),
            cap=80,
        )

        def current_spending() -> dict[str, Any]:
            return skill_spending(
                skills,
                bases=bases,
                occupation_skills=budget["occupation_skills"],
            )

        def trim(kind: str, limit: int) -> None:
            """按预算类别回收超出的点数，避免职业点/兴趣点互相挤占。"""
            spent_key = f"{kind}_spent"
            while True:
                spending = current_spending()
                if spending[spent_key] <= limit:
                    return
                candidates = [
                    skill_id
                    for skill_id, value in skills.items()
                    if int(value) > int(bases.get(skill_id, 0))
                    and (
                        (kind == "occupation")
                        == (skill_id in budget["occupation_skills"])
                    )
                ]
                if not candidates:
                    return
                skill_id = max(
                    candidates,
                    key=lambda item: skills[item] - int(bases.get(item, 0)),
                )
                skills[skill_id] -= 1

        # CoC 中职业点只能用于职业技能、兴趣点可用于任意技能；
        # 分别回收超支，保证回复里的“已用/剩余”不会出现负数。
        trim("occupation", int(budget["occupation_points"]))
        trim("interest", int(budget["personal_points"]))
        # 再兜底一次总花费（两类点数之和）。
        total_budget = int(budget["occupation_points"]) + int(budget["personal_points"])
        overflow = current_spending()["total_spent"] - total_budget
        while overflow > 0:
            candidates = [
                skill_id
                for skill_id, value in skills.items()
                if value > int(bases.get(skill_id, 0))
            ]
            if not candidates:
                break
            skill_id = max(
                candidates,
                key=lambda item: skills[item] - int(bases.get(item, 0)),
            )
            skills[skill_id] -= 1
            overflow -= 1
        sheet["skills"] = skills
        sheet["skill_labels"] = labels
        return sheet

    def skill_prompt(self) -> str:
        return (
            "CoC 7e 技能预算：职业点按职业公式，兴趣点=INT×2；"
            "信用评级按职业区间；创建阶段不能提升克苏鲁神话；技能上限 99。"
            "标准技能与基础值由服务端按预算自动分配，不需要你完整输出。"
            "只有玩家要求目录外技能时，才在 skills 里新增 "
            "`custom_<短英文/拼音>`，并在 skill_labels 写中文名。"
        )

    def skill_points_text(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> str:
        characteristics = dict(sheet.get("characteristics") or {})
        budget = skill_budget(characteristics, str(sheet.get("occupation") or ""))
        spending = skill_spending(
            sheet.get("skills") or {},
            bases=budget["bases"],
            occupation_skills=budget["occupation_skills"],
        )
        total = int(budget["occupation_points"]) + int(budget["personal_points"])
        labels = dict(sheet.get("skill_labels") or {})
        custom = [
            f"{labels.get(skill_id, skill_id)} {value}"
            for skill_id, value in (sheet.get("skills") or {}).items()
            if skill_id not in COC_SKILL_IDS and int(value or 0) > 0
        ]
        text = (
            f"技能点：职业点 {spending['occupation_spent']}/"
            f"{budget['occupation_points']}，兴趣点 "
            f"{spending['interest_spent']}/{budget['personal_points']}，"
            f"总计 {spending['total_spent']}/{total}。"
        )
        if custom:
            text += " 自定义技能：" + "、".join(custom) + "。"
        return text

    def apply_custom_skill_request(
        self, sheet: dict[str, Any], text: str
    ) -> dict[str, Any]:
        """从“添加自定义技能：X”这类指令中解析并写入自定义技能。"""
        patterns = (
            r"自定义技能[：: ]*[「“\"]?(?:叫|名为)?"
            r"([\u4e00-\u9fa5A-Za-z0-9·]{2,12})",
            r"(?:添加|新增|加)(?:一个|个)?技能[：: ]*[「“\"]?"
            r"(?:叫|名为)?([\u4e00-\u9fa5A-Za-z0-9·]{2,12})",
        )
        label = ""
        for pattern in patterns:
            match = re.search(pattern, text or "")
            if match:
                label = match.group(1).strip()
                break
        if not label:
            return sheet
        if label in set(COC_SKILL_LABELS.values()):
            return sheet
        labels = dict(sheet.get("skill_labels") or {})
        if label in labels.values():
            return sheet
        slug = re.sub(r"[^a-z0-9]+", "_", label.lower()).strip("_")
        if not slug:
            slug = hashlib.sha1(label.encode("utf-8")).hexdigest()[:8]
        skill_id = f"custom_{slug}"[:64]
        skills = dict(sheet.get("skills") or {})
        # 新创建技能默认值为 1；重复创建不覆盖已有投入。
        skills.setdefault(skill_id, 1)
        labels[skill_id] = label
        sheet["skills"] = skills
        sheet["skill_labels"] = labels
        removed = [
            str(item)
            for item in (sheet.get("removed_skills") or [])
            if str(item) != skill_id
        ]
        sheet["removed_skills"] = removed
        return sheet


    def skill_warnings(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> list[str]:
        warnings: list[str] = []
        if requirements.get("skill_points") and sheet.get("skills"):
            budget = skill_budget(
                sheet.get("characteristics") or {},
                str(sheet.get("occupation") or ""),
            )
            spending = skill_spending(
                sheet.get("skills") or {},
                bases=budget["bases"],
                occupation_skills=budget["occupation_skills"],
            )
            total = int(budget["occupation_points"]) + int(budget["personal_points"])
            if spending["total_spent"] > total:
                warnings.append(f"技能点超出 {spending['total_spent'] - total} 点")
        return warnings

    def raised_skills(self, sheet: dict[str, Any]) -> list[str]:
        try:
            bases = skill_budget(
                sheet.get("characteristics") or {},
                str(sheet.get("occupation") or ""),
            )["bases"]
        except Exception:
            return []
        return [
            skill_id
            for skill_id, value in (sheet.get("skills") or {}).items()
            if int(value) > int(bases.get(skill_id, 0))
        ]
