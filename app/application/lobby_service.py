"""模式大厅用例：每个档案一个独立大厅。

三套大厅共享好友/角色库能力，但：
- 背景风格与标签不同；
- 角色面板由各自规则引擎生成；
- 只有 DnD 与自定义开放墓地，CoC 不显示墓地。
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from app.application.ruleset_registry import RuleSetRegistry
from app.domain.content import ContentPack
from app.domain.errors import GameError
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Profile
from app.infrastructure.db.repositories.catalog import CatalogRepository
from app.infrastructure.db.repositories.lobby import LobbyRepository
from app.infrastructure.db.repositories.profile import ProfileRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.factory import default_registry

MODE_CONFIG: dict[str, dict[str, Any]] = {
    "coc": {
        "ruleset_id": "coc7e",
        "content_pack_hint": "core_coc7e",
        "title": "CoC 大厅",
        "background": "coc",
        "tags": ["宇宙恐怖", "调查", "理智", "d100"],
        "graveyard": False,
    },
    "dnd": {
        "ruleset_id": "dnd5e_srd",
        "content_pack_hint": "core_dnd5e_srd",
        "title": "DnD 大厅",
        "background": "dnd",
        "tags": ["奇幻", "地城", "战斗", "d20"],
        "graveyard": True,
    },
    "custom": {
        "ruleset_id": "custom_d100",
        "content_pack_hint": "custom_lighthouse",
        "title": "自定义大厅",
        "background": "custom",
        "tags": ["灯塔", "雨夜", "版本化", "d100"],
        "graveyard": True,
    },
}


class LobbyService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        profile_repo: ProfileRepository | None = None,
        catalog_repo: CatalogRepository | None = None,
        lobby_repo: LobbyRepository | None = None,
        ruleset_registry: RuleSetRegistry | None = None,
        content_loader: ContentPackLoader | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.profile_repo = profile_repo or ProfileRepository()
        self.catalog_repo = catalog_repo or CatalogRepository()
        self.lobby_repo = lobby_repo or LobbyRepository()
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()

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

            characters = self.profile_repo.list_characters(session, profile.id)
            graveyard = (
                [
                    self._character_dict(character)
                    for character in characters
                    if character.status == "dead"
                ]
                if config["graveyard"]
                else []
            )
            rooms = self.lobby_repo.list_open_rooms(session, config["ruleset_id"])
            for room in rooms:
                room["mine"] = room["host_profile_id"] == profile.id
            official_presets = [
                {
                    "id": item.id,
                    "title": item.title,
                    "premise": item.summary.get("premise", ""),
                    "duration_min": item.duration_min,
                    "players": item.players,
                    "content_pack_id": pack.id,
                    "content_pack_version": pack.version,
                }
                for item in pack.modules.values()
            ]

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
                        "graveyard": bool(config["graveyard"]),
                    },
                    "official_presets": official_presets,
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
                    },
                    "pregen": (
                        {"id": pregen.id, "name": pregen.name} if pregen else None
                    ),
                    "character_panel": asdict(panel),
                    "characters": [
                        self._character_dict(character) for character in characters
                    ],
                    "graveyard": graveyard,
                },
            }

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
            "version": character.version,
        }
