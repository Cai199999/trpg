"""角色创建用例：按档案规则生成表单、校验并保存角色卡。"""

from __future__ import annotations

import copy
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.mode_agent import ensure_profile_mode
from app.application.mode_config import MODE_CONFIG
from app.application.ruleset_registry import RuleSetRegistry
from app.domain.character_readiness import is_pending_character_sheet
from app.domain.character_theme import ensure_theme_color, is_valid_theme_color
from app.domain.character_labels import (
    COC_CHARACTERISTIC_LABELS,
    CUSTOM_ATTRIBUTE_LABELS,
    DND_ABILITY_LABELS,
    GENDER_OPTIONS,
)
from app.domain.coc_skills import (
    COC_SKILL_CATALOG,
    COC_SKILL_IDS,
    catalog_payload as coc_skill_catalog_payload,
    skill_base_values,
    skill_budget,
    skill_spending,
)
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.domain.mode_labels import master_label_for_slot
from app.domain.play_mode import room_play_mode
from app.domain.rulesets.base import RuleSet
from app.domain.story_briefing import build_roleplay_character_context
from app.domain.traits import get_traits
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import (
    Character,
    CharacterRevision,
    Room,
    RoomCharacter,
    RoomMember,
    utcnow,
)
from app.infrastructure.db.repositories.catalog import CatalogRepository
from app.infrastructure.db.repositories.profile import ProfileRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.factory import default_registry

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
# 等待区创建角色：主 Agent 给出属性最低要求，玩家在点数池内自由分配。
# points 不需要全部用完，服务端只校验“不低于最低值、不超上限、不超点数池”。
ROOM_ATTRIBUTE_SCHEMES: dict[str, dict[str, Any]] = {
    "custom": {
        "path": "attributes",
        "keys": CUSTOM_ATTRIBUTES,
        "base": 8,
        "total": 20,
        "max": 18,
    },
    "coc": {
        "path": "characteristics",
        "keys": COC_CHARACTERISTICS,
        "base": 40,
        "total": 100,
        "max": 90,
    },
    "dnd": {
        "path": "abilities",
        "keys": DND_ABILITIES,
        "base": 8,
        "total": 27,
        "max": 15,
    },
}
DND_POINT_COSTS = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9}
ROOM_AVATAR_OPTIONS = [
    "/static/images/avatar-detective.svg",
    "/static/images/avatar-scholar.svg",
    "/static/images/avatar-ranger.svg",
    "/static/images/avatar-medic.svg",
    "/static/images/avatar-occultist.svg",
]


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


class CharacterService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        profile_repo: ProfileRepository | None = None,
        catalog_repo: CatalogRepository | None = None,
        ruleset_registry: RuleSetRegistry | None = None,
        content_loader: ContentPackLoader | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.profile_repo = profile_repo or ProfileRepository()
        self.catalog_repo = catalog_repo or CatalogRepository()
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()

    def get_form(self, profile_id: int) -> dict[str, Any]:
        with db_session() as session:
            (
                user,
                profile,
                config,
                version,
                ruleset,
                pack,
                pregen,
            ) = self._resolve(session, profile_id)
            default_sheet = ruleset.initial_character(
                pregen=pregen.sheet if pregen else None, pack=pack
            )
            # 大厅创建角色只要求满足规则集最低值，不读取故事要求。
            scheme = ROOM_ATTRIBUTE_SCHEMES[profile.slot]
            minimums = {key: int(scheme["base"]) for key in scheme["keys"]}
            base_sheet = self._room_base_sheet(
                slot=profile.slot,
                ruleset=ruleset,
                pack=pack,
                minimums=minimums,
                scheme=scheme,
            )
            requirements = {
                "source": "ruleset",
                "attribute_path": scheme["path"],
                "minimums": minimums,
                "recommended": dict(minimums),
                "party": [],
                "maximums": {key: scheme["max"] for key in scheme["keys"]},
                "points_total": scheme["total"],
                "points_spent": 0,
                "points_remaining": scheme["total"],
                "points_semantics": "bonus_above_minimum",
                "points_note": (
                    "points_total 是高于规则最低值的可追加点数，"
                    "不是所有属性数值的总和。"
                ),
                "cost_map": (
                    {str(key): value for key, value in DND_POINT_COSTS.items()}
                    if profile.slot == "dnd"
                    else None
                ),
                "notes": "大厅创建只需满足规则集最低属性；点数不必全部用完。",
            }
            if profile.slot == "coc":
                requirements["skill_points"] = self._coc_skill_requirements(
                    base_sheet.get("characteristics") or minimums,
                    str(base_sheet.get("occupation") or ""),
                )
            characters = self.profile_repo.list_characters(session, profile.id)
            return {
                "profile": {
                    "id": profile.id,
                    "slot": profile.slot,
                    "display_name": profile.display_name,
                },
                "mode": profile.slot,
                "ruleset": {
                    "id": ruleset.descriptor.id,
                    "version": version,
                    "name": ruleset.descriptor.name,
                },
                "default_sheet": default_sheet,
                "base_sheet": base_sheet,
                "requirements": requirements,
                "avatar_options": ROOM_AVATAR_OPTIONS,
                "form": self._form_for(profile.slot, pack, sheet=base_sheet),
                "pregen": ({"id": pregen.id, "name": pregen.name} if pregen else None),
                "characters": [
                    self._character_dict(character) for character in characters
                ],
            }

    def room_character_form(self, room_id: int, profile_id: int) -> dict[str, Any]:
        """等待区创建角色面板的数据源。

        与大厅表单不同：不读取预设角色，只给主 Agent 推导出的属性最低要求、
        可用点数池与基础背景字段；点数不要求全部用完。
        """
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            profile = self.profile_repo.get_profile(session, profile_id)
            if profile is None or profile.user_id != user.id:
                raise GameError(
                    "PROFILE_NOT_FOUND",
                    f"档案不存在或不属于当前账号：{profile_id}",
                    404,
                )
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile.id,
                )
            )
            if member is None and room.host_profile_id != profile.id:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            slot = {
                "coc7e": "coc",
                "dnd5e_srd": "dnd",
            }.get(room.ruleset_id, "custom")
            scheme = ROOM_ATTRIBUTE_SCHEMES[slot]
            story_requirements = (room.run_sheet_json or {}).get(
                "character_requirements"
            ) or {}
            if story_requirements.get("minimums"):
                minimums = {
                    key: int(story_requirements["minimums"].get(key, scheme["base"]))
                    for key in scheme["keys"]
                }
            else:
                minimums = self._room_attribute_minimums(room, scheme)
            recommended = {
                key: int(
                    (story_requirements.get("recommended") or {}).get(
                        key, minimums[key]
                    )
                )
                for key in scheme["keys"]
            }
            party = list(story_requirements.get("party") or [])
            notes = str(story_requirements.get("notes") or "").strip()

            # 主 Agent 可以把本局角色要求写进 room.state_json；缺省时用故事值。
            override = (room.state_json or {}).get("character_requirements") or {}
            for key, value in (override.get("minimums") or {}).items():
                if key in minimums:
                    try:
                        minimums[key] = max(minimums[key], int(value))
                    except (TypeError, ValueError):
                        continue
            for key, value in (override.get("recommended") or {}).items():
                if key in recommended:
                    try:
                        recommended[key] = max(recommended[key], int(value))
                    except (TypeError, ValueError):
                        continue
            if override.get("party"):
                party = list(override["party"])
            notes = str(override.get("notes") or notes).strip()
            # GM 模式：故事最低值不再硬性约束，完全交给 GM 与玩家。
            if room.dm_mode:
                minimums = {key: int(scheme["base"]) for key in scheme["keys"]}
                recommended = dict(minimums)
                party = []
                notes = "主持人模式：属性要求由主持人决定；仅保留规则集最低值。"
            try:
                points_total = int(override.get("points_total") or scheme["total"])
            except (TypeError, ValueError):
                points_total = int(scheme["total"])
            base_sheet = self._room_base_sheet(
                slot=slot,
                ruleset=ruleset,
                pack=pack,
                minimums=minimums,
                scheme=scheme,
            )
            points = {
                "total": points_total,
                "spent": 0,
                "remaining": points_total,
            }
            requirements = {
                "source": "ai_gm",
                "attribute_path": scheme["path"],
                "minimums": minimums,
                "recommended": recommended,
                "party": party,
                "maximums": {key: scheme["max"] for key in scheme["keys"]},
                "points_total": points["total"],
                "points_spent": points["spent"],
                "points_remaining": points["remaining"],
                "points_semantics": "bonus_above_minimum",
                "points_note": (
                    "points_total 是高于 minimums 的可追加点数，"
                    "不是所有属性数值的总和。"
                ),
                "cost_map": (
                    {str(key): value for key, value in DND_POINT_COSTS.items()}
                    if slot == "dnd"
                    else None
                ),
                "notes": notes
                or (
                    f"根据本局「{room.title}」的故事要求："
                    "属性达到最低值即可，剩余点数不必全部用完。"
                ),
            }
            if slot == "coc":
                requirements["skill_points"] = self._coc_skill_requirements(
                    base_sheet.get("characteristics") or minimums,
                    str(base_sheet.get("occupation") or ""),
                )
            state = room.state_json if isinstance(room.state_json, dict) else {}
            story_source = str(
                getattr(room, "story_source", None)
                or state.get("story_source")
                or "preset"
            )
            story_context = build_roleplay_character_context(
                room.run_sheet_json or {},
                state,
                play_mode=room_play_mode(room),
                story_source=story_source,
            )
            viewer_member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile_id,
                )
            )
            room_members = {
                member.id: member
                for member in session.scalars(
                    select(RoomMember).where(RoomMember.room_id == room.id)
                ).all()
            }
            existing_characters: list[dict[str, str]] = []
            seen_existing: set[str] = set()
            for row in session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all():
                if viewer_member is not None and row.member_id == viewer_member.id:
                    continue
                # AI 玩家仅公开姓名/职业/主题色摘要，进入提示词用于避免重名/重色；
                # 完整卡与暗线不会通过此列表泄露。
                sheet = dict(row.state_json or row.snapshot_json or {})
                if is_pending_character_sheet(sheet):
                    continue
                name = str(sheet.get("name") or "").strip()
                if not name or name.casefold() in seen_existing:
                    continue
                seen_existing.add(name.casefold())
                existing_characters.append(
                    {
                        "name": name,
                        "occupation": str(
                            sheet.get("occupation") or sheet.get("class") or ""
                        ).strip(),
                        "theme_color": str(sheet.get("theme_color") or ""),
                    }
                )
            sessions = state.get("character_agent_sessions")
            if isinstance(sessions, dict):
                for key, entry in sessions.items():
                    if str(key) == str(profile_id) or not isinstance(entry, dict):
                        continue
                    agent_sheet = entry.get("agent_sheet")
                    if not isinstance(agent_sheet, dict):
                        continue
                    name = str(agent_sheet.get("name") or "").strip()
                    if not name or name.casefold() in seen_existing:
                        continue
                    seen_existing.add(name.casefold())
                    existing_characters.append(
                        {
                            "name": name,
                            "occupation": str(
                                agent_sheet.get("occupation")
                                or agent_sheet.get("class")
                                or ""
                            ).strip(),
                            "theme_color": str(
                                agent_sheet.get("theme_color") or ""
                            ),
                        }
                    )
            if isinstance(story_context, dict):
                story_context = copy.deepcopy(story_context)
                story_context["existing_characters"] = existing_characters
            session_entry = (
                sessions.get(str(profile_id))
                if isinstance(sessions, dict)
                else None
            )
            character_agent_session = (
                copy.deepcopy(session_entry)
                if isinstance(session_entry, dict)
                else None
            )
            return {
                "mode": slot,
                "room": {"id": room.id, "title": room.title},
                "ruleset": {
                    "id": ruleset.descriptor.id,
                    "version": version,
                    "name": ruleset.descriptor.name,
                },
                "requirements": requirements,
                "base_sheet": base_sheet,
                "form": {"sections": self._room_form_sections(slot, scheme, minimums)},
                "avatar_options": ROOM_AVATAR_OPTIONS,
                "story_context": story_context,
                "existing_characters": existing_characters,
                "character_agent_session": character_agent_session,
            }

    def validate_room_character_sheet(
        self,
        room_id: int,
        profile_id: int,
        sheet: dict[str, Any],
    ) -> dict[str, Any]:
        """校验并归一化等待区角色卡（最低属性、上限与点数池）。"""
        form = self.room_character_form(room_id, profile_id)
        requirements = form["requirements"]
        path = requirements["attribute_path"]
        minimums = requirements["minimums"]
        maximums = requirements["maximums"]
        merged = self._merge_sheet(form["base_sheet"], sheet)
        # 删除技能是显式移除，不能被基础卡合并回来。
        merged_skills = dict(merged.get("skills") or {})
        for skill_id in merged.get("removed_skills") or []:
            merged_skills.pop(str(skill_id), None)
        merged["skills"] = merged_skills
        raw_attributes = merged.get(path) or {}
        values: dict[str, int] = {}
        errors: list[str] = []
        for key, minimum in minimums.items():
            try:
                value = int(raw_attributes.get(key, minimum))
            except (TypeError, ValueError):
                errors.append(f"{key} 必须是整数")
                continue
            if value < int(minimum):
                errors.append(f"{key} 不能低于最低要求 {minimum}")
            if value > int(maximums[key]):
                errors.append(f"{key} 不能超过上限 {maximums[key]}")
            values[key] = value
        merged[path] = values
        spent = self._point_spent(
            values,
            minimums,
            cost_map=DND_POINT_COSTS if form["mode"] == "dnd" else None,
        )
        if spent > int(requirements["points_total"]):
            errors.append(f"属性点超出 {spent - int(requirements['points_total'])} 点")
        name = str(merged.get("name") or "").strip()
        if not name:
            errors.append("角色名不能为空")
        if form["mode"] == "coc":
            errors.extend(self._validate_coc_skills(merged, requirements))
        if errors:
            raise GameError("CHARACTER_POINTS_INVALID", "；".join(errors), 422)

        if form["mode"] == "custom":
            # 自定义 d100 的资源由属性推导，保存时重新计算。
            con = int(values.get("con", minimums.get("con", 8)))
            intelligence = int(values.get("int", minimums.get("int", 8)))
            merged["hp"] = merged["max_hp"] = max(1, 6 + con)
            merged["sanity"] = merged["max_sanity"] = max(1, 40 + intelligence)
        return merged

    def create_room_character(
        self,
        room_id: int,
        profile_id: int,
        sheet: dict[str, Any],
    ) -> dict[str, Any]:
        """校验等待区创建的角色：最低属性、上限与点数池，不要求点数用完。"""
        merged = self.validate_room_character_sheet(room_id, profile_id, sheet)
        return self.create_character(
            profile_id,
            str(merged.get("name") or ""),
            merged,
            origin="room",
        )

    def _assert_ruleset_minimums(self, slot: str, sheet: dict[str, Any]) -> None:
        """大厅创建/导入只校验规则集最低属性，不强制点数用完。"""
        scheme = ROOM_ATTRIBUTE_SCHEMES.get(slot)
        if not scheme:
            return
        values = sheet.get(scheme["path"]) or {}
        errors: list[str] = []
        for key in scheme["keys"]:
            try:
                value = int(values.get(key, scheme["base"]))
            except (TypeError, ValueError):
                errors.append(f"{key} 必须是整数")
                continue
            if value < int(scheme["base"]):
                errors.append(f"{key} 不能低于规则最低值 {scheme['base']}")
        if errors:
            raise GameError("CHARACTER_MINIMUM_INVALID", "；".join(errors), 422)

    def _room_attribute_minimums(
        self, room: Room, scheme: dict[str, Any]
    ) -> dict[str, int]:
        """主 Agent 的最低属性要求：规则基线 + 关键节点显式 attr 要求。"""
        minimums = {key: int(scheme["base"]) for key in scheme["keys"]}
        for node in (room.run_sheet_json or {}).get("key_nodes", []):
            for capability in node.get("recommended_capabilities", []) or []:
                for requirement in capability.get("any_of", []) or []:
                    attr = requirement.get("attr")
                    gte = requirement.get("gte")
                    if attr in minimums and isinstance(gte, int):
                        minimums[attr] = max(minimums[attr], gte)
        return minimums

    def _room_base_sheet(
        self,
        *,
        slot: str,
        ruleset: RuleSet,
        pack: ContentPack,
        minimums: dict[str, int],
        scheme: dict[str, Any],
    ) -> dict[str, Any]:
        """构造不继承预设的空白角色卡；资源按最低属性推导。"""
        if slot == "custom":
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

        base = ruleset.initial_character(pack=pack)
        base[scheme["path"]] = dict(minimums)
        base["skills"] = {}
        base["name"] = "未命名角色"
        base["secret_line"] = ""
        base["avatar"] = None
        # 清空派生值，让规则引擎按最低属性重新计算。
        base["derived"] = {}
        if slot == "coc":
            # 技能从 7e 基础值开始；玩家再用职业点/兴趣点加值。
            base["skills"] = skill_base_values(minimums)
            # 自定义技能的中文名；id -> label。
            base["skill_labels"] = {}
            base["removed_skills"] = []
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
        else:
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

    def _room_form_sections(
        self, slot: str, scheme: dict[str, Any], minimums: dict[str, int]
    ) -> list[dict[str, Any]]:
        master_label = master_label_for_slot(slot)
        path = scheme["path"]
        max_value = int(scheme["max"])
        labels = {
            "coc": COC_CHARACTERISTIC_LABELS,
            "dnd": DND_ABILITY_LABELS,
            "custom": CUSTOM_ATTRIBUTE_LABELS,
        }[slot]
        attribute_fields = [
            _field(
                key,
                f"{key.upper()} {labels.get(key, '')}".strip(),
                f"{path}.{key}",
                "number",
                min=int(minimums[key]),
                max=max_value,
            )
            for key in scheme["keys"]
        ]
        if slot == "coc":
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
            ]
        elif slot == "dnd":
            meta = [
                _field("name", "姓名", "name"),
                _field("race", "种族", "race"),
                _field("class", "职业", "class"),
                _field("level", "等级", "level", "number", min=1, max=1),
            ]
            background = [_field("background", "背景故事", "background", "textarea")]
        else:
            meta = [
                _field("name", "姓名", "name"),
                _field("occupation", "身份", "occupation"),
            ]
            background = [_field("story", "人物与背景", "story", "textarea")]
        # 暗线可选：只有玩家本人、AI GM/房主 DM 与该玩家角色 Agent 知道。
        background.append(
            _field(
                "secret_line",
                f"暗线（选填，仅自己 / Agent / {master_label} 可见）",
                "secret_line",
                "textarea",
            )
        )
        sections = [
            {"id": "meta", "title": "基本信息", "fields": meta},
            {"id": "attributes", "title": "属性", "fields": attribute_fields},
        ]
        if slot == "coc":
            sections.append(
                {
                    "id": "skills",
                    "title": "技能（职业点 / 兴趣点）",
                    "fields": self._coc_skill_fields(minimums),
                }
            )
        sections.append({"id": "background", "title": "背景", "fields": background})
        return sections

    def _coc_skill_fields(
        self, characteristics: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """CoC 技能输入项；基础值随 DEX/EDU 动态变化。"""
        bases = skill_base_values(characteristics)
        fields: list[dict[str, Any]] = []
        for item in COC_SKILL_CATALOG:
            skill_id = item["id"]
            if skill_id == "cthulhu_mythos":
                # 创建阶段不可用点数提升，避免玩家直接购买神话技能。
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

    def _coc_skill_requirements(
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

    def _validate_coc_skills(
        self,
        sheet: dict[str, Any],
        requirements: dict[str, Any] | None = None,
    ) -> list[str]:
        """校验 CoC 技能：基础值、0-99 与职业点+兴趣点总预算。

        为了兼容官方示例卡（如 Harvey Walters 的信用评级 41），
        职业点是否只花在职业列表上只做提示，不做硬性拒绝；
        总预算必须严格遵守。
        """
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

    def attribute_points(
        self, sheet: dict[str, Any], requirements: dict[str, Any]
    ) -> dict[str, int]:
        """按当前角色卡计算属性点：总池、已用、剩余。"""
        path = requirements["attribute_path"]
        minimums = requirements["minimums"]
        raw = sheet.get(path) or {}
        values = {
            key: int(raw.get(key, minimum))
            for key, minimum in minimums.items()
            if str(raw.get(key, minimum)).lstrip("-").isdigit()
        }
        cost_map = None
        if requirements.get("cost_map"):
            cost_map = {
                int(key): int(value) for key, value in requirements["cost_map"].items()
            }
        spent = self._point_spent(values, minimums, cost_map=cost_map)
        total = int(requirements["points_total"])
        return {"total": total, "spent": spent, "remaining": total - spent}

    def _point_spent(
        self,
        values: dict[str, int],
        minimums: dict[str, int],
        *,
        cost_map: dict[int, int] | None = None,
    ) -> int:
        if cost_map:
            return sum(
                max(
                    0,
                    int(cost_map.get(value, 0))
                    - int(cost_map.get(int(minimums[key]), 0)),
                )
                for key, value in values.items()
            )
        return sum(
            max(0, int(value) - int(minimums[key])) for key, value in values.items()
        )

    def _merge_sheet(
        self, base: dict[str, Any], incoming: dict[str, Any]
    ) -> dict[str, Any]:
        merged = copy.deepcopy(base)
        for key, value in (incoming or {}).items():
            if isinstance(value, dict) and isinstance(merged.get(key), dict):
                merged[key].update(copy.deepcopy(value))
            else:
                merged[key] = copy.deepcopy(value)
        return merged

    def create_character(
        self,
        profile_id: int,
        name: str | None,
        sheet: dict[str, Any],
        origin: str = "lobby",
    ) -> dict[str, Any]:
        with db_session() as session:
            (
                user,
                profile,
                config,
                version,
                ruleset,
                pack,
                pregen,
            ) = self._resolve(session, profile_id)
            report = ruleset.validate_character(sheet, pack=pack)
            if not report.ok:
                raise GameError(
                    "CHARACTER_SCHEMA_INVALID",
                    "; ".join(issue.message for issue in report.issues),
                    422,
                )
            normalized = report.normalized or copy.deepcopy(sheet)
            had_theme_color = is_valid_theme_color(normalized.get("theme_color"))
            ensure_theme_color(
                normalized,
                exclude=self._used_theme_colors(session, profile.id),
            )
            if origin != "room":
                self._assert_ruleset_minimums(profile.slot, normalized)
            if profile.slot == "coc" and origin != "room":
                skill_errors = self._validate_coc_skills(normalized)
                if skill_errors:
                    raise GameError(
                        "CHARACTER_POINTS_INVALID",
                        "；".join(skill_errors),
                        422,
                    )
            character_name = (
                name or str(normalized.get("name") or "").strip() or "未命名角色"
            )
            # 幂等：同一档案、规则、名字与完整角色卡重复提交时直接返回已有角色。
            existing = self._find_existing_character(
                session,
                profile.id,
                config["ruleset_id"],
                character_name,
                normalized,
                origin=origin if origin in {"lobby", "room"} else "lobby",
                tags=[],
                ignore_theme_color=not had_theme_color,
            )
            if existing is not None:
                return self._character_dict(existing)
            active_count = len(
                session.scalars(
                    select(Character.id).where(
                        Character.profile_id == profile.id,
                        Character.status != "deleted",
                    )
                ).all()
            )
            if active_count >= 50:
                raise GameError(
                    "CHARACTER_LIMIT_REACHED",
                    "角色库已满（50 个）。请先删除最早创建的非收藏角色。",
                    409,
                )
            character = Character(
                owner_id=user.id,
                profile_id=profile.id,
                ruleset_id=config["ruleset_id"],
                ruleset_version=version,
                schema_version=ruleset.descriptor.character_schema_version,
                content_pack_id=pack.id,
                content_pack_version=pack.version,
                name=character_name,
                sheet_json=normalized,
                origin=origin if origin in {"lobby", "room"} else "lobby",
                tags_json=[],
                status="active",
                version=1,
                updated_at=utcnow(),
            )
            session.add(character)
            session.flush()
            session.add(
                CharacterRevision(
                    character_id=character.id,
                    version=1,
                    sheet_json=normalized,
                    ruleset_id=config["ruleset_id"],
                    ruleset_version=version,
                    schema_version=ruleset.descriptor.character_schema_version,
                    change_note="created",
                )
            )
            return self._character_dict(character)

    def update_character(
        self,
        profile_id: int,
        character_id: int,
        sheet: dict[str, Any],
        name: str | None = None,
    ) -> dict[str, Any]:
        """编辑角色库里的已有角色：校验后原地更新并留一版修订。"""
        with db_session() as session:
            character = session.get(Character, character_id)
            if (
                character is None
                or character.profile_id != profile_id
                or character.status == "deleted"
            ):
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"角色不存在：{character_id}", 404
                )
            if character.origin == "retained" or "retained" in set(
                character.tags_json or []
            ):
                raise GameError(
                    "CHARACTER_RETAINED_LOCKED",
                    "保留角色不能再编辑",
                    409,
                )
            (
                _user,
                profile,
                config,
                version,
                ruleset,
                pack,
                _pregen,
            ) = self._resolve(session, profile_id)
            if character.ruleset_id != config["ruleset_id"]:
                raise GameError(
                    "CHARACTER_RULESET_MISMATCH",
                    "角色规则集与当前档案不一致",
                    409,
                )
            report = ruleset.validate_character(sheet, pack=pack)
            if not report.ok:
                raise GameError(
                    "CHARACTER_SCHEMA_INVALID",
                    "; ".join(issue.message for issue in report.issues),
                    422,
                )
            normalized = report.normalized or copy.deepcopy(sheet)
            ensure_theme_color(
                normalized,
                exclude=self._used_theme_colors(
                    session, profile.id, exclude_character_id=character.id
                ),
            )
            if profile.slot == "coc":
                skill_errors = self._validate_coc_skills(normalized)
                if skill_errors:
                    raise GameError(
                        "CHARACTER_POINTS_INVALID",
                        "；".join(skill_errors),
                        422,
                    )
            character_name = (
                name
                or str(normalized.get("name") or "").strip()
                or character.name
                or "未命名角色"
            )
            if character.sheet_json == normalized and character.name == character_name:
                return self._character_dict(character)
            character.name = character_name
            character.sheet_json = normalized
            character.version = int(character.version or 1) + 1
            character.updated_at = utcnow()
            session.add(
                CharacterRevision(
                    character_id=character.id,
                    version=character.version,
                    sheet_json=normalized,
                    ruleset_id=character.ruleset_id or config["ruleset_id"],
                    ruleset_version=character.ruleset_version or version,
                    schema_version=character.schema_version
                    or ruleset.descriptor.character_schema_version,
                    change_note="updated",
                )
            )
            return self._character_dict(character)

    def import_character(self, profile_id: int, data: dict[str, Any]) -> dict[str, Any]:
        with db_session() as session:
            (
                _user,
                _profile,
                config,
                version,
                ruleset,
                _pack,
                _pregen,
            ) = self._resolve(session, profile_id)
        sheet = data.get("sheet") if isinstance(data.get("sheet"), dict) else data
        declared = data.get("ruleset") or {}
        declared_id = declared.get("id") or data.get("ruleset_id")
        declared_version = declared.get("version") or data.get("ruleset_version")
        allowed_ids = {config["ruleset_id"], ruleset.descriptor.id}
        if declared_id and declared_id not in allowed_ids:
            raise GameError(
                "CHARACTER_RULESET_MISMATCH",
                f"导入角色属于 {declared_id}，与当前档案 {config['ruleset_id']} 不一致",
                422,
            )
        if declared_version and declared_version != version:
            raise GameError(
                "CHARACTER_RULESET_MISMATCH",
                f"导入角色版本 {declared_version} 与当前规则版本 {version} 不一致",
                422,
            )
        name = data.get("name") or sheet.get("name")
        return self.create_character(profile_id, name, sheet)

    def retain_from_room(self, room_id: int, profile_id: int) -> dict[str, Any]:
        """赛后保留角色：把本局当前角色状态写回角色库，并打上 retained 标签。

        - 房间必须已结束；
        - 角色来自角色库时原地升级为 retained，不复制新卡；
        - 角色来自预制卡（没有 character_id）时新建一张保留角色。
        """
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.status != "ended":
                raise GameError("ROOM_NOT_ENDED", "这局还没有结束", 409)
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile_id,
                )
            )
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                raise GameError("ROOM_CHARACTER_MISSING", "本局没有角色卡", 409)

            sheet = copy.deepcopy(
                room_character.state_json or room_character.snapshot_json or {}
            )
            state = dict(room.state_json or {})
            lifecycle = dict(state.get("lifecycle") or {})
            hardcore_death = (
                room.difficulty == "hardcore"
                and str(lifecycle.get("status") or "") == "dead"
            )
            permanent_madness = (
                str(lifecycle.get("status") or "") == "permanent_madness"
            )
            if hardcore_death:
                sheet = copy.deepcopy(
                    room_character.snapshot_json or room_character.state_json or {}
                )
                sheet["traits"] = get_traits(room_character.state_json or sheet)
                sheet["inventory"] = []
                sheet["lifecycle_status"] = "dead"
            elif permanent_madness:
                sheet["lifecycle_status"] = "permanent_madness"
            target_character_id = room_character.character_id
            ensure_theme_color(
                sheet,
                exclude=self._used_theme_colors(
                    session,
                    profile_id,
                    exclude_character_id=target_character_id,
                ),
            )
            name = str(sheet.get("name") or "保留角色")
            character = (
                session.get(Character, room_character.character_id)
                if room_character.character_id
                else None
            )
            if character is not None and character.profile_id != profile_id:
                character = None

            if character is None:
                character = Character(
                    owner_id=int(member.user_id or room.host_id),
                    profile_id=profile_id,
                    ruleset_id=room_character.ruleset_id or room.ruleset_id,
                    ruleset_version=room_character.ruleset_version
                    or room.ruleset_version,
                    schema_version=room_character.schema_version
                    or room.character_schema_version,
                    content_pack_id=room_character.content_pack_id
                    or room.content_pack_id,
                    content_pack_version=room_character.content_pack_version
                    or room.content_pack_version,
                    name=name,
                    sheet_json=sheet,
                    origin="retained",
                    tags_json=(
                        ["retained", "dead"] if hardcore_death else ["retained"]
                    ),
                    status=(
                        "dead"
                        if hardcore_death
                        else "permanent_madness" if permanent_madness else "active"
                    ),
                    adventure_count=1,
                    version=1,
                    updated_at=utcnow(),
                )
                session.add(character)
                session.flush()
                session.add(
                    CharacterRevision(
                        character_id=character.id,
                        version=1,
                        sheet_json=sheet,
                        ruleset_id=character.ruleset_id,
                        ruleset_version=character.ruleset_version or "",
                        schema_version=character.schema_version,
                        change_note="retained_from_room",
                    )
                )
            else:
                sheet["adventure_count"] = int(character.adventure_count or 0)
                if hardcore_death:
                    character.status = "dead"
                    character.tags_json = sorted(
                        set(character.tags_json or []) | {"dead"}
                    )
                elif permanent_madness:
                    character.status = "permanent_madness"
                already_retained = (
                    "retained" in set(character.tags_json or [])
                    and character.sheet_json == sheet
                )
                if not already_retained:
                    character.sheet_json = sheet
                    character.name = name
                    character.origin = "retained"
                    character.tags_json = sorted(
                        set(character.tags_json or []) | {"retained"}
                    )
                    character.version = int(character.version or 1) + 1
                    character.updated_at = utcnow()
                    session.add(
                        CharacterRevision(
                            character_id=character.id,
                            version=character.version,
                            sheet_json=sheet,
                            ruleset_id=character.ruleset_id,
                            ruleset_version=character.ruleset_version or "",
                            schema_version=character.schema_version,
                            change_note="retained_from_room",
                        )
                    )
            room_character.character_id = character.id
            self.repo.append_event(
                session,
                room,
                "character.retained",
                "system",
                "table",
                "system",
                None,
                {
                    "member_id": member.id,
                    "character_id": character.id,
                    "name": character.name,
                },
            )
            return self._character_dict(character)

    def get_character_detail(
        self, profile_id: int, character_id: int
    ) -> dict[str, Any]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            character = session.get(Character, character_id)
            if (
                character is None
                or character.profile_id != profile_id
                or character.status == "deleted"
                or character.owner_id != user.id
            ):
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"角色不存在：{character_id}", 404
                )
            data = self._character_dict(character)
            data["sheet"] = character.sheet_json or {}
            return data

    def set_favorite(
        self, profile_id: int, character_id: int, favorite: bool
    ) -> dict[str, Any]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            character = session.get(Character, character_id)
            if (
                character is None
                or character.profile_id != profile_id
                or character.status == "deleted"
                or character.owner_id != user.id
            ):
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"角色不存在：{character_id}", 404
                )
            character.is_favorite = bool(favorite)
            character.updated_at = utcnow()
            return self._character_dict(character)

    def delete_character(self, profile_id: int, character_id: int) -> dict[str, Any]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            character = session.get(Character, character_id)
            if (
                character is None
                or character.profile_id != profile_id
                or character.status == "deleted"
                or character.owner_id != user.id
            ):
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"角色不存在：{character_id}", 404
                )
            if character.is_favorite:
                raise GameError(
                    "CHARACTER_FAVORITE_LOCKED",
                    "收藏角色不能删除，请先取消收藏",
                    409,
                )
            character.status = "deleted"
            character.deleted_at = utcnow()
            character.updated_at = utcnow()
            return {"id": character.id, "deleted": True}

    def dedupe_characters(self, profile_id: int) -> dict[str, Any]:
        """软删除同档案下完全相同的重复角色，保留最早一条。"""
        with db_session() as session:
            (_user, profile, _config, _version, _ruleset, _pack, _pregen) = (
                self._resolve(session, profile_id)
            )
            characters = list(
                session.scalars(
                    select(Character)
                    .where(
                        Character.profile_id == profile.id,
                        Character.status == "active",
                    )
                    .order_by(Character.id)
                ).all()
            )
            seen: set[tuple[Any, ...]] = set()
            deleted: list[int] = []
            for character in characters:
                key = (
                    character.ruleset_id,
                    character.name,
                    character.origin or "lobby",
                    tuple(sorted(character.tags_json or [])),
                    json.dumps(
                        character.sheet_json,
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                )
                if key in seen:
                    character.status = "deleted"
                    character.deleted_at = utcnow()
                    deleted.append(character.id)
                else:
                    seen.add(key)
            return {
                "kept": len(seen),
                "deleted_ids": deleted,
            }

    def _find_existing_character(
        self,
        session: Session,
        profile_id: int,
        ruleset_id: str,
        name: str,
        sheet: dict[str, Any],
        *,
        origin: str = "lobby",
        tags: list[str] | None = None,
        ignore_theme_color: bool = False,
    ) -> Character | None:
        rows = session.scalars(
            select(Character).where(
                Character.profile_id == profile_id,
                Character.ruleset_id == ruleset_id,
                Character.name == name,
                Character.status != "deleted",
            )
        ).all()
        expected_tags = sorted(tags or [])
        for character in rows:
            existing_sheet = dict(character.sheet_json or {})
            expected_sheet = dict(sheet or {})
            if ignore_theme_color:
                existing_sheet.pop("theme_color", None)
                expected_sheet.pop("theme_color", None)
            if (
                existing_sheet == expected_sheet
                and (character.origin or "lobby") == origin
                and sorted(character.tags_json or []) == expected_tags
            ):
                return character
        return None

    @staticmethod
    def _used_theme_colors(
        session: Session,
        profile_id: int,
        *,
        exclude_character_id: int | None = None,
    ) -> set[str]:
        rows = session.scalars(
            select(Character).where(
                Character.profile_id == profile_id,
                Character.status != "deleted",
            )
        ).all()
        colors: set[str] = set()
        for row in rows:
            if exclude_character_id is not None and row.id == exclude_character_id:
                continue
            sheet = row.sheet_json if isinstance(row.sheet_json, dict) else {}
            color = str(sheet.get("theme_color") or "").strip()
            if is_valid_theme_color(color):
                colors.add(color.lower())
        return colors

    def _resolve(
        self, session: Session, profile_id: int
    ) -> tuple[Any, Any, dict[str, Any], str, RuleSet, ContentPack, Any]:
        user = self.repo.get_or_create_demo_user(session)
        profile = self.profile_repo.get_profile(session, profile_id)
        if profile is None or profile.user_id != user.id:
            raise GameError(
                "PROFILE_NOT_FOUND",
                f"档案不存在或不属于当前账号：{profile_id}",
                404,
            )
        config = MODE_CONFIG.get(profile.slot)
        if config is None:
            raise GameError(
                "PROFILE_MODE_UNSUPPORTED",
                f"档案模式不受支持：{profile.slot}",
                422,
            )
        ensure_profile_mode(profile, config["ruleset_id"])
        version_record = self.catalog_repo.get_default_version(
            session, config["ruleset_id"]
        )
        if version_record is None:
            raise GameError(
                "RULESET_VERSION_NOT_SUPPORTED",
                f"规则系统没有默认版本：{config['ruleset_id']}",
                404,
            )
        version = version_record.version
        ruleset = self.ruleset_registry.resolve(config["ruleset_id"], version)
        pack = self._pack_for(config, version)
        pregen = next(iter(pack.pregens.values()), None)
        return user, profile, config, version, ruleset, pack, pregen

    def _pack_for(self, config: dict[str, Any], version: str) -> ContentPack:
        for pack in self.content_loader.load_all():
            if (
                pack.id == config["content_pack_hint"]
                and version in pack.supported_versions
            ):
                return pack
        for pack in self.content_loader.load_all():
            if (
                pack.ruleset_id == config["ruleset_id"]
                and version in pack.supported_versions
            ):
                return pack
        raise GameError(
            "CONTENT_PACK_NOT_FOUND",
            f"没有支持 {config['ruleset_id']}@{version} 的内容包",
            404,
        )

    def _form_for(
        self,
        slot: str,
        pack: ContentPack,
        *,
        sheet: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        master_label = master_label_for_slot(slot)
        if slot == "coc":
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
                                f"{key.upper()} "
                                f"{COC_CHARACTERISTIC_LABELS.get(key, '')}",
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
                        "fields": self._coc_skill_fields(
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
                            _field(
                                "ideology",
                                "信念",
                                "background.ideology",
                                "textarea",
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
        if slot == "dnd":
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
                                f"{key.upper()} " f"{DND_ABILITY_LABELS.get(key, '')}",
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
                            _field("background", "背景故事", "background", "textarea"),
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
                            f"{key.upper()} " f"{CUSTOM_ATTRIBUTE_LABELS.get(key, '')}",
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

    def _character_dict(self, character: Character) -> dict[str, Any]:
        sheet = character.sheet_json or {}
        background = sheet.get("background")
        if isinstance(background, dict):
            background_text = str(
                background.get("personal_description")
                or background.get("ideology")
                or ""
            )
        elif isinstance(background, str):
            background_text = background
        else:
            background_text = str(sheet.get("story", "") or "")
        return {
            "id": character.id,
            "name": character.name,
            "ruleset_id": character.ruleset_id,
            "ruleset_version": character.ruleset_version,
            "schema_version": character.schema_version,
            "content_pack_id": character.content_pack_id,
            "content_pack_version": character.content_pack_version,
            "status": character.status,
            "adventure_count": int(character.adventure_count or 0),
            "version": character.version,
            "origin": character.origin or "lobby",
            "tags": list(character.tags_json or []),
            "retained": "retained" in set(character.tags_json or []),
            "favorite": bool(character.is_favorite),
            "avatar": sheet.get("avatar"),
            "theme_color": str(sheet.get("theme_color") or ""),
            "occupation": sheet.get("occupation") or sheet.get("class") or "",
            "background": background_text,
        }
