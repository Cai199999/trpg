"""模式大厅用例：每个档案一个独立大厅。

三套大厅共享好友/角色库能力，但：
- 背景风格与标签不同；
- 角色面板由各自规则引擎生成；
- 只有 DnD 与自定义开放墓地，CoC 不显示墓地。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from app.application.mode_agent import ensure_profile_mode
from app.application.mode_config import MODE_CONFIG
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.ruleset_registry import RuleSetRegistry
from app.domain.character_visibility import visible_characters
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.domain.preset_pool import build_preset_pool, public_preset_pool
from app.domain.tags import catalog_payload
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Profile
from app.infrastructure.db.repositories.catalog import CatalogRepository
from app.infrastructure.db.repositories.lobby import LobbyRepository
from app.infrastructure.db.repositories.profile import ProfileRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.factory import default_registry


class LobbyService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        profile_repo: ProfileRepository | None = None,
        catalog_repo: CatalogRepository | None = None,
        lobby_repo: LobbyRepository | None = None,
        ruleset_registry: RuleSetRegistry | None = None,
        content_loader: ContentPackLoader | None = None,
        room_service: RoomService | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.profile_repo = profile_repo or ProfileRepository()
        self.catalog_repo = catalog_repo or CatalogRepository()
        self.lobby_repo = lobby_repo or LobbyRepository()
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()
        self.room_service = room_service or RoomService()

    def get_lobby(self, profile_id: int) -> dict[str, Any]:
        with db_session() as session:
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
            module = next(iter(pack.modules.values()))
            pregen = next(iter(pack.pregens.values()), None)
            sheet = ruleset.initial_character(
                pregen=pregen.sheet if pregen else None, pack=pack
            )
            panel = ruleset.build_panel(sheet, state={})

            characters = visible_characters(
                self.profile_repo.list_characters(session, profile.id)
            )
            dead_characters = [
                self._character_dict(character)
                for character in characters
                if character.status == "dead"
            ]
            # CoC 默认关闭墓地；只有硬核死亡（带 dead 标签）才按需显示。
            hardcore_dead = [
                self._character_dict(character)
                for character in characters
                if character.status == "dead"
                and "dead" in set(character.tags_json or [])
            ]
            graveyard_enabled = bool(config["graveyard"] or hardcore_dead)
            graveyard = dead_characters if config["graveyard"] else hardcore_dead
            rooms = self.lobby_repo.list_open_rooms(
                session, config["ruleset_id"], profile_id=profile.id
            )
            for room in rooms:
                room["mine"] = room["host_profile_id"] == profile.id
            official_presets = [
                {
                    "id": item.id,
                    "title": item.title,
                    "premise": item.summary.get("premise", ""),
                    "duration_min": item.duration_min,
                    "players": item.players,
                    "preset_tier": item.preset_tier,
                    "content_pack_id": pack.id,
                    "content_pack_version": pack.version,
                }
                for item in pack.modules.values()
            ]
            pregen_payload = self._pregen_payload(pregen) if pregen else None
            for preset in official_presets:
                # 每个预设故事只展示属于自己模组的独立角色池，不共享内容包全集。
                preset["pregens"] = public_preset_pool(
                    build_preset_pool(pack, preset["id"], "preset")
                )

            return {
                "profile": self._profile_dict(profile),
                "lobby": {
                    "mode": profile.slot,
                    "title": config["title"],
                    "background": config["background"],
                    "tags": list(config["tags"]),
                    "features": {
                        "friends": True,
                        "characters": True,
                        "graveyard": graveyard_enabled,
                    },
                    "official_presets": official_presets,
                    "tag_catalog": catalog_payload(profile.slot),
                    "content_pack": {
                        "id": pack.id,
                        "version": pack.version,
                    },
                    "rooms": rooms,
                    "ruleset": {
                        "id": ruleset.descriptor.id,
                        "version": version,
                        "name": ruleset.descriptor.name,
                        "attribution": ruleset.descriptor.attribution,
                    },
                    "module": {
                        "id": module.id,
                        "title": module.title,
                        "premise": module.summary.get("premise", ""),
                        "duration_min": module.duration_min,
                        "players": module.players,
                        "preset_tier": module.preset_tier,
                    },
                    "pregen": pregen_payload,
                    "character_panel": asdict(panel),
                    "characters": [
                        self._character_dict(character) for character in characters
                    ],
                    "graveyard": graveyard,
                },
            }

    def match(self, profile_id: int, tags: list[str]) -> dict[str, Any]:
        """按偏好标签匹配：优先复用自己同标签的等待中房间，否则新建。"""
        tags = [tag for tag in tags if tag]
        with db_session() as session:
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

            for room in self.lobby_repo.list_open_rooms(
                session, config["ruleset_id"], profile_id=profile.id
            ):
                if (
                    room["host_profile_id"] == profile.id
                    and room["status"] == "lobby"
                    and room["member_count"] < room["max_players"]
                    and tags
                    and set(tags) & set(room.get("tags", []))
                ):
                    return {
                        "room_id": room["id"],
                        "created": False,
                        "matched": True,
                    }

            pack = self._pack_for(config, version)
            module = next(iter(pack.modules.values()))
            pool = build_preset_pool(pack, module.id, "preset")
            first_pool_entry = pool[0] if pool else None
            character = (
                {"source": "pregen", "id": first_pool_entry["id"]}
                if first_pool_entry
                else None
            )

        room_id = self.room_service.create_room(
            RoomCreateSpec(
                profile_id=profile.id,
                ruleset_id=config["ruleset_id"],
                ruleset_version=version,
                content_pack_id=pack.id,
                module_id=module.id,
                tags=tags,
                character=character,
            )
        )
        return {"room_id": room_id, "created": True, "matched": False}

    def _pack_for(self, config: dict[str, Any], version: str) -> ContentPack:
        candidates = [
            pack
            for pack in self.content_loader.load_all()
            if pack.ruleset_id == config["ruleset_id"]
            and version in pack.supported_versions
        ]
        if not candidates:
            raise GameError(
                "CONTENT_PACK_NOT_FOUND",
                f"没有支持 {config['ruleset_id']}@{version} 的内容包",
                404,
            )
        for pack in candidates:
            if pack.id == config["content_pack_hint"]:
                return pack
        return candidates[0]

    @staticmethod
    def _pregen_payload(pregen) -> dict[str, Any]:
        """预制卡在大厅/预设列表里的展示信息。"""
        sheet = dict(pregen.sheet or {})
        background = sheet.get("background")
        if isinstance(background, dict):
            background = background.get("personal_description") or ""
        return {
            "id": pregen.id,
            "name": pregen.name,
            "avatar": str(sheet.get("avatar") or ""),
            "occupation": str(sheet.get("occupation") or sheet.get("class") or ""),
            "background": str(background or sheet.get("story") or ""),
        }

    def _profile_dict(self, profile: Profile) -> dict[str, Any]:
        return {
            "id": profile.id,
            "slot": profile.slot,
            "family": profile.family,
            "display_name": profile.display_name,
            "avatar_url": profile.avatar_url,
        }

    def _character_dict(self, character) -> dict[str, Any]:
        return {
            "id": character.id,
            "name": character.name,
            "ruleset_id": character.ruleset_id,
            "ruleset_version": character.ruleset_version,
            "schema_version": character.schema_version,
            "status": character.status,
            "adventure_count": int(character.adventure_count or 0),
            "version": character.version,
        }
