"""角色创建用例：按档案规则生成表单、校验并保存角色卡。"""

from __future__ import annotations

import copy
import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.mode_config import MODE_CONFIG
from app.application.ruleset_registry import RuleSetRegistry
from app.domain.character_labels import (
    COC_CHARACTERISTIC_LABELS,
    CUSTOM_ATTRIBUTE_LABELS,
    DND_ABILITY_LABELS,
)
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.domain.rulesets.base import RuleSet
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
COC_SKILLS = (
    ("spot_hidden", "侦查"),
    ("listen", "聆听"),
    ("library_use", "图书馆使用"),
    ("psychology", "心理学"),
    ("fighting_brawl", "格斗（斗殴）"),
    ("dodge", "闪避"),
    ("firearms_handgun", "射击（手枪）"),
    ("occult", "神秘学"),
    ("first_aid", "急救"),
)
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
                "form": self._form_for(profile.slot, pack),
                "pregen": ({"id": pregen.id, "name": pregen.name} if pregen else None),
                "characters": [
                    self._character_dict(character) for character in characters
                ],
            }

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
            )
            if existing is not None:
                return self._character_dict(existing)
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
                    tags_json=["retained"],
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
                        sheet_json=sheet,
                        ruleset_id=character.ruleset_id,
                        ruleset_version=character.ruleset_version or "",
                        schema_version=character.schema_version,
                        change_note="retained_from_room",
                    )
                )
            else:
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
            seen: set[tuple[str, str, str]] = set()
            deleted: list[int] = []
            for character in characters:
                key = (
                    character.ruleset_id,
                    character.name,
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
    ) -> Character | None:
        rows = session.scalars(
            select(Character).where(
                Character.profile_id == profile_id,
                Character.ruleset_id == ruleset_id,
                Character.name == name,
                Character.status != "deleted",
            )
        ).all()
        for character in rows:
            if character.sheet_json == sheet:
                return character
        return None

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

    def _form_for(self, slot: str, pack: ContentPack) -> dict[str, Any]:
        if slot == "coc":
            return {
                "sections": [
                    {
                        "id": "meta",
                        "title": "基本信息",
                        "fields": [
                            _field("name", "姓名", "name"),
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
                            for key, label in COC_SKILLS
                        ],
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
                            _field("background", "背景故事", "background", "textarea")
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
                    "fields": [_field("story", "人物与背景", "story", "textarea")],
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
            "version": character.version,
            "origin": character.origin or "lobby",
            "tags": list(character.tags_json or []),
            "retained": "retained" in set(character.tags_json or []),
            "avatar": sheet.get("avatar"),
            "occupation": sheet.get("occupation") or sheet.get("class") or "",
            "background": background_text,
        }
