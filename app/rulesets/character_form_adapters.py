"""角色创建表单/校验规则适配器（按模式隔离，共享 CharacterService 只调用接口）。"""

from __future__ import annotations

from typing import Any

from app.domain.character_labels import CUSTOM_ATTRIBUTE_LABELS, GENDER_OPTIONS
from app.rulesets.coc7e.character_rules import COC_CHARACTERISTIC_LABELS
from app.rulesets.dnd5e.character_rules import DND_ABILITY_LABELS
from app.domain.coc_skills import (
    COC_SKILL_CATALOG,
    COC_SKILL_IDS,
    catalog_payload as coc_skill_catalog_payload,
    skill_base_values,
    skill_budget,
    skill_spending,
)


def _field(
    field_id: str,
    label: str,
    path: str,
    kind: str = "text",
    **extra: Any,
) -> dict[str, Any]:
    return {"id": field_id, "label": label, "path": path, "kind": kind, **extra}


def _skill_options() -> list[dict[str, str]]:
    return [
        {"value": "none", "label": "不熟练"},
        {"value": "proficient", "label": "熟练"},
        {"value": "expertise", "label": "专精"},
    ]


COC_CHARACTERISTICS = ("str", "con", "siz", "dex", "app", "int", "pow", "edu")
DND_ABILITIES = ("str", "dex", "con", "int", "wis", "cha")
DND_SKILLS = (
    ("athletics", "运动"),
    ("stealth", "隐匿"),
    ("investigation", "调查"),
    ("perception", "察觉"),
    ("insight", "洞悉"),
    ("survival", "生存"),
    ("persuasion", "说服"),
    ("intimidation", "威吓"),
)
CUSTOM_ATTRIBUTES = ("str", "dex", "int", "con", "cha")
CUSTOM_SKILLS = (
    ("athletics", "运动"),
    ("investigation", "调查"),
    ("occult", "神秘学"),
    ("listen", "聆听"),
)
DND_POINT_COSTS = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9}


class CharacterFormAdapter:
    slot = ""
    scheme: dict[str, Any] = {}
    attribute_labels: dict[str, str] = {}

    def point_cost_map(self) -> dict[str, int] | None:
        return None

    def extra_requirements(
        self, base_sheet: dict[str, Any], minimums: dict[str, int]
    ) -> dict[str, Any]:
        return {}

    def room_base_sheet(
        self,
        *,
        ruleset: Any,
        pack: Any,
        minimums: dict[str, int],
        scheme: dict[str, Any],
    ) -> dict[str, Any]:
        raise NotImplementedError

    def room_form_sections(
        self, scheme: dict[str, Any], minimums: dict[str, int], master_label: str
    ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def form_for(
        self, pack: Any, *, sheet: dict[str, Any] | None = None, master_label: str = ""
    ) -> dict[str, Any]:
        raise NotImplementedError

    def validate_room_sheet(
        self,
        merged: dict[str, Any],
        requirements: dict[str, Any],
        values: dict[str, int],
        minimums: dict[str, int],
    ) -> list[str]:
        return []

    def validate_saved_sheet(self, sheet: dict[str, Any]) -> list[str]:
        return []


class CoCFormAdapter(CharacterFormAdapter):
    slot = "coc"
    scheme = {
        "path": "characteristics",
        "keys": COC_CHARACTERISTICS,
        "base": 40,
        "total": 100,
        "max": 90,
    }
    attribute_labels = COC_CHARACTERISTIC_LABELS

    def extra_requirements(
        self, base_sheet: dict[str, Any], minimums: dict[str, int]
    ) -> dict[str, Any]:
        return {
            "skill_points": self._skill_requirements(
                base_sheet.get("characteristics") or minimums,
                str(base_sheet.get("occupation") or ""),
            )
        }

    def room_base_sheet(
        self,
        *,
        ruleset: Any,
        pack: Any,
        minimums: dict[str, int],
        scheme: dict[str, Any],
    ) -> dict[str, Any]:
        base = ruleset.initial_character(pack=pack)
        base[scheme["path"]] = dict(minimums)
        base["skills"] = skill_base_values(minimums)
        base["skill_labels"] = {}
        base["removed_skills"] = []
        base["name"] = "未命名角色"
        base["secret_line"] = ""
        base["avatar"] = None
        base["derived"] = {}
        base["gender"] = ""
        base["occupation"] = ""
        base["age"] = None
        base["luck"] = 0
        base["background"] = {"personal_description": "", "ideology": ""}
        base["key_connections"] = ""
        base["important_person"] = ""
        base["meaningful_place"] = ""
        base["precious_item"] = ""
        base["inventory"] = []
        base["combat"] = {"weapons": [], "armor": 0, "conditions": []}
        base["mythos"] = {"cthulhu_mythos": 0, "sanity_effects": []}
        report = ruleset.validate_character(base, pack=pack)
        normalized = report.normalized or base
        normalized["name"] = ""
        return normalized

    def _skill_fields(self, characteristics: dict[str, Any]) -> list[dict[str, Any]]:
        bases = skill_base_values(characteristics)
        fields: list[dict[str, Any]] = []
        for item in COC_SKILL_CATALOG:
            skill_id = item["id"]
            if skill_id == "cthulhu_mythos":
                continue
            base = int(bases.get(skill_id, 0))
            fields.append(
                _field(
                    skill_id,
                    f"{item['label']}（基础 {base}）",
                    f"skills.{skill_id}",
                    "number",
                    min=base,
                    max=99,
                    skill_id=skill_id,
                    base=base,
                    deletable=True,
                )
            )
        return fields

    def _skill_requirements(
        self, characteristics: dict[str, Any], occupation_text: str
    ) -> dict[str, Any]:
        budget = skill_budget(characteristics, occupation_text)
        return {
            **budget,
            "max_skill": 99,
            "points_note": (
                "职业技能点由职业公式决定（记者/医生/教授/作家为 EDU×4；"
                "私家侦探/警探为 EDU×2+DEX×2；士兵为 EDU×2+STR×2）；"
                "兴趣点 = INT×2。职业点用于职业技能，兴趣点可加在任意技能；"
                "创建阶段不能提升克苏鲁神话。"
            ),
            "credit_note": "信用评级建议范围仅供参考，KP 可按背景放宽。",
            "catalog": coc_skill_catalog_payload(),
        }

    def validate_saved_sheet(self, sheet: dict[str, Any]) -> list[str]:
        characteristics = sheet.get("characteristics") or {}
        occupation_text = str(sheet.get("occupation") or "")
        budget = skill_budget(characteristics, occupation_text)
        spending = skill_spending(
            sheet.get("skills") or {},
            bases=budget["bases"],
            occupation_skills=budget["occupation_skills"],
        )
        errors = list(spending["invalid"])
        removed = set(sheet.get("removed_skills") or [])
        for skill_id in sheet.get("skills") or {}:
            if skill_id in removed:
                errors.append(f"技能已删除，不能继续分配：{skill_id}")
        labels = sheet.get("skill_labels") or {}
        builtin = set(COC_SKILL_IDS)
        for skill_id, value in (sheet.get("skills") or {}).items():
            if skill_id in builtin:
                continue
            if not str(labels.get(skill_id) or "").strip():
                errors.append(f"自定义技能 {skill_id} 缺少名称")
            try:
                if int(value) > 99:
                    errors.append(f"自定义技能 {skill_id} 不能超过 99")
            except (TypeError, ValueError):
                pass
        total_budget = int(budget["occupation_points"]) + int(budget["personal_points"])
        if spending["total_spent"] > total_budget:
            errors.append(
                f"技能点超出 {spending['total_spent'] - total_budget} 点"
                f"（职业点 {budget['occupation_points']} + "
                f"兴趣点 {budget['personal_points']} = {total_budget}）"
            )
        return errors

    def validate_room_sheet(
        self,
        merged: dict[str, Any],
        requirements: dict[str, Any],
        values: dict[str, int],
        minimums: dict[str, int],
    ) -> list[str]:
        return self.validate_saved_sheet(merged)

    def room_form_sections(
        self, scheme: dict[str, Any], minimums: dict[str, int], master_label: str
    ) -> list[dict[str, Any]]:
        path = scheme["path"]
        max_value = int(scheme["max"])
        attribute_fields = [
            _field(
                key,
                f"{key.upper()} {self.attribute_labels.get(key, '')}".strip(),
                f"{path}.{key}",
                "number",
                min=int(minimums[key]),
                max=max_value,
            )
            for key in scheme["keys"]
        ]
        meta = [
            _field("name", "姓名", "name"),
            _field(
                "gender",
                "性别（可选）",
                "gender",
                "select",
                options=list(GENDER_OPTIONS),
            ),
            _field("occupation", "职业", "occupation"),
            _field("age", "年龄", "age", "number", min=1, max=120),
        ]
        background = [
            _field(
                "personal_description",
                "人物描述",
                "background.personal_description",
                "textarea",
            ),
            _field("ideology", "信念", "background.ideology", "textarea"),
            _field(
                "key_connections",
                "关键连接（每行一人或一段关系）",
                "key_connections",
                "textarea",
            ),
            _field("important_person", "重要之人", "important_person"),
            _field("meaningful_place", "意义深长之地", "meaningful_place"),
            _field("precious_item", "珍贵之物", "precious_item"),
            _field(
                "secret_line",
                f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                "secret_line",
                "textarea",
            ),
        ]
        return [
            {"id": "meta", "title": "基本信息", "fields": meta},
            {"id": "attributes", "title": "属性", "fields": attribute_fields},
            {
                "id": "skills",
                "title": "技能（职业点 / 兴趣点）",
                "fields": self._skill_fields(minimums),
            },
            {"id": "background", "title": "背景", "fields": background},
        ]

    def form_for(
        self, pack: Any, *, sheet: dict[str, Any] | None = None, master_label: str = ""
    ) -> dict[str, Any]:
        return {
            "sections": [
                {
                    "id": "meta",
                    "title": "基本信息",
                    "fields": [
                        _field("name", "姓名", "name"),
                        _field(
                            "gender",
                            "性别（可选）",
                            "gender",
                            "select",
                            options=list(GENDER_OPTIONS),
                        ),
                        _field("occupation", "职业", "occupation"),
                        _field("age", "年龄", "age", "number", min=1, max=120),
                    ],
                },
                {
                    "id": "characteristics",
                    "title": "属性",
                    "fields": [
                        _field(
                            key,
                            f"{key.upper()} {COC_CHARACTERISTIC_LABELS.get(key, '')}",
                            f"characteristics.{key}",
                            "number",
                            min=1,
                            max=99,
                        )
                        for key in COC_CHARACTERISTICS
                    ],
                },
                {
                    "id": "skills",
                    "title": "技能（职业点 / 兴趣点）",
                    "fields": self._skill_fields(
                        (sheet or {}).get("characteristics") or {}
                    ),
                },
                {
                    "id": "background",
                    "title": "背景",
                    "fields": [
                        _field(
                            "personal_description",
                            "人物描述",
                            "background.personal_description",
                            "textarea",
                        ),
                        _field("ideology", "信念", "background.ideology", "textarea"),
                        _field(
                            "secret_line",
                            f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                            "secret_line",
                            "textarea",
                        ),
                    ],
                },
            ]
        }


class DnDFormAdapter(CharacterFormAdapter):
    slot = "dnd"
    scheme = {
        "path": "abilities",
        "keys": DND_ABILITIES,
        "base": 8,
        "total": 27,
        "max": 15,
    }
    attribute_labels = DND_ABILITY_LABELS

    def point_cost_map(self) -> dict[str, int] | None:
        return {str(key): value for key, value in DND_POINT_COSTS.items()}

    def room_base_sheet(
        self,
        *,
        ruleset: Any,
        pack: Any,
        minimums: dict[str, int],
        scheme: dict[str, Any],
    ) -> dict[str, Any]:
        base = ruleset.initial_character(pack=pack)
        base[scheme["path"]] = dict(minimums)
        base["skills"] = {}
        base["name"] = "未命名角色"
        base["secret_line"] = ""
        base["avatar"] = None
        base["derived"] = {}
        base["race"] = ""
        base["class"] = ""
        base["level"] = 1
        base["alignment"] = ""
        base["background"] = ""
        base["attacks"] = []
        base["spells"] = {}
        base["slots"] = {}
        base["equipment"] = []
        base["currency"] = {}
        base["saves"] = {key: False for key in scheme["keys"]}
        report = ruleset.validate_character(base, pack=pack)
        normalized = report.normalized or base
        normalized["name"] = ""
        return normalized

    def room_form_sections(
        self, scheme: dict[str, Any], minimums: dict[str, int], master_label: str
    ) -> list[dict[str, Any]]:
        path = scheme["path"]
        max_value = int(scheme["max"])
        attribute_fields = [
            _field(
                key,
                f"{key.upper()} {DND_ABILITY_LABELS.get(key, '')}".strip(),
                f"{path}.{key}",
                "number",
                min=int(minimums[key]),
                max=max_value,
            )
            for key in scheme["keys"]
        ]
        meta = [
            _field("name", "姓名", "name"),
            _field("race", "种族", "race"),
            _field("class", "职业", "class"),
            _field("level", "等级", "level", "number", min=1, max=1),
        ]
        background = [
            _field("background", "背景故事", "background", "textarea"),
            _field(
                "secret_line",
                f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                "secret_line",
                "textarea",
            ),
        ]
        return [
            {"id": "meta", "title": "基本信息", "fields": meta},
            {"id": "attributes", "title": "属性", "fields": attribute_fields},
            {"id": "background", "title": "背景", "fields": background},
        ]

    def form_for(
        self, pack: Any, *, sheet: dict[str, Any] | None = None, master_label: str = ""
    ) -> dict[str, Any]:
        return {
            "sections": [
                {
                    "id": "meta",
                    "title": "基本信息",
                    "fields": [
                        _field("name", "姓名", "name"),
                        _field("race", "种族", "race"),
                        _field("class", "职业", "class"),
                        _field("level", "等级", "level", "number", min=1, max=20),
                    ],
                },
                {
                    "id": "abilities",
                    "title": "属性",
                    "fields": [
                        _field(
                            key,
                            f"{key.upper()} {DND_ABILITY_LABELS.get(key, '')}",
                            f"abilities.{key}",
                            "number",
                            min=1,
                            max=30,
                        )
                        for key in DND_ABILITIES
                    ],
                },
                {
                    "id": "skills",
                    "title": "技能熟练",
                    "fields": [
                        _field(
                            key,
                            label,
                            f"skills.{key}",
                            "select",
                            options=_skill_options(),
                        )
                        for key, label in DND_SKILLS
                    ],
                },
                {
                    "id": "background",
                    "title": "背景",
                    "fields": [
                        _field(
                            "background", "背景故事", "background", "textarea"
                        ),
                        _field(
                            "secret_line",
                            f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                            "secret_line",
                            "textarea",
                        ),
                    ],
                },
            ]
        }


class CustomFormAdapter(CharacterFormAdapter):
    slot = "custom"
    scheme = {
        "path": "attributes",
        "keys": CUSTOM_ATTRIBUTES,
        "base": 8,
        "total": 20,
        "max": 18,
    }
    attribute_labels = CUSTOM_ATTRIBUTE_LABELS

    def room_base_sheet(
        self,
        *,
        ruleset: Any,
        pack: Any,
        minimums: dict[str, int],
        scheme: dict[str, Any],
    ) -> dict[str, Any]:
        con = int(minimums.get("con", scheme["base"]))
        intelligence = int(minimums.get("int", scheme["base"]))
        return {
            "name": "",
            "occupation": "",
            "hp": max(1, 6 + con),
            "max_hp": max(1, 6 + con),
            "sanity": max(1, 40 + intelligence),
            "max_sanity": max(1, 40 + intelligence),
            "attributes": dict(minimums),
            "skills": {},
            "inventory": [],
            "story": "",
            "secret_line": "",
            "avatar": None,
        }

    def validate_room_sheet(
        self,
        merged: dict[str, Any],
        requirements: dict[str, Any],
        values: dict[str, int],
        minimums: dict[str, int],
    ) -> list[str]:
        con = int(values.get("con", minimums.get("con", 8)))
        intelligence = int(values.get("int", minimums.get("int", 8)))
        merged["hp"] = merged["max_hp"] = max(1, 6 + con)
        merged["sanity"] = merged["max_sanity"] = max(1, 40 + intelligence)
        return []

    def room_form_sections(
        self, scheme: dict[str, Any], minimums: dict[str, int], master_label: str
    ) -> list[dict[str, Any]]:
        path = scheme["path"]
        max_value = int(scheme["max"])
        attribute_fields = [
            _field(
                key,
                f"{key.upper()} {CUSTOM_ATTRIBUTE_LABELS.get(key, '')}".strip(),
                f"{path}.{key}",
                "number",
                min=int(minimums[key]),
                max=max_value,
            )
            for key in scheme["keys"]
        ]
        return [
            {
                "id": "meta",
                "title": "基本信息",
                "fields": [
                    _field("name", "姓名", "name"),
                    _field("occupation", "身份", "occupation"),
                ],
            },
            {"id": "attributes", "title": "属性", "fields": attribute_fields},
            {
                "id": "background",
                "title": "背景",
                "fields": [
                    _field("story", "人物与背景", "story", "textarea"),
                    _field(
                        "secret_line",
                        f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                        "secret_line",
                        "textarea",
                    ),
                ],
            },
        ]

    def form_for(
        self, pack: Any, *, sheet: dict[str, Any] | None = None, master_label: str = ""
    ) -> dict[str, Any]:
        return {
            "sections": [
                {
                    "id": "meta",
                    "title": "基本信息",
                    "fields": [_field("name", "姓名", "name")],
                },
                {
                    "id": "attributes",
                    "title": "属性",
                    "fields": [
                        _field(
                            key,
                            f"{key.upper()} {CUSTOM_ATTRIBUTE_LABELS.get(key, '')}",
                            f"attributes.{key}",
                            "number",
                            min=1,
                            max=99,
                        )
                        for key in CUSTOM_ATTRIBUTES
                    ],
                },
                {
                    "id": "skills",
                    "title": "技能",
                    "fields": [
                        _field(
                            key,
                            label,
                            f"skills.{key}",
                            "number",
                            min=0,
                            max=99,
                        )
                        for key, label in CUSTOM_SKILLS
                    ],
                },
                {
                    "id": "background",
                    "title": "背景",
                    "fields": [
                        _field("story", "人物与背景", "story", "textarea"),
                        _field(
                            "secret_line",
                            f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                            "secret_line",
                            "textarea",
                        ),
                    ],
                },
            ]
        }


_FORM_ADAPTERS: dict[str, CharacterFormAdapter] = {
    "coc": CoCFormAdapter(),
    "dnd": DnDFormAdapter(),
    "custom": CustomFormAdapter(),
}


def character_form_for_slot(slot: str | None) -> CharacterFormAdapter:
    return _FORM_ADAPTERS.get(str(slot or "").strip()) or CustomFormAdapter()


def form_slot_supported(slot: str | None) -> bool:
    return str(slot or "").strip() in _FORM_ADAPTERS
