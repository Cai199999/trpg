"""建房用例：按档案、规则版本、内容包、模组与角色创建房间。

房间创建时一次性锁定：
- ruleset_id + ruleset_version
- character_schema_version
- content_pack_id + content_pack_version
- module_id
之后这些字段不可改，保证旧局回放不受默认版本变化影响。
"""

from __future__ import annotations

import copy
import secrets
import string
import time
from dataclasses import dataclass, field, replace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.mode_agent import ensure_profile_mode
from app.application.ruleset_registry import RuleSetRegistry
from app.application.story_generator_service import StoryGeneratorService
from app.application.story_service import StoryService
from app.application.story_pipeline_service import StoryPipelineService
from app.config import settings
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.content import ContentPack, ModuleData
from app.domain.errors import GameError
from app.domain.room_state import should_skip_story_prep
from app.domain.story_inputs import (
    ADVENTURE_STORAGE_MAX_CHARS,
    clip_adventure,
)
from app.domain.rulesets.base import RuleSet
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import (
    Character,
    ItemInstance,
    Profile,
    Room,
    RoomCharacter,
    RoomMember,
    Scene,
    utcnow,
)
from app.infrastructure.db.repositories.catalog import CatalogRepository
from app.infrastructure.db.repositories.profile import ProfileRepository
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.factory import default_registry

_CODE_ALPHABET = string.ascii_uppercase + string.digits


@dataclass
class RoomCreateSpec:
    profile_id: int
    ruleset_id: str
    content_pack_id: str
    module_id: str | None = None
    ruleset_version: str | None = None
    content_pack_version: str | None = None
    difficulty: str = "standard"
    dm_mode: bool = False
    title: str | None = None
    adventure: str = ""
    character: dict[str, Any] | None = None
    tags: list[str] = field(default_factory=list)
    story_source: str = "preset"
    time_target_min: int | None = None
    # 用户显式选择是否对当前房间开启分层 LLM；None 交给默认策略（长局/短局 fallback）。
    story_pipeline_llm: bool | None = None
    visibility: str = "public"
    allow_late_join: bool = False
    allow_custom_character: bool = True


class RoomService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        profile_repo: ProfileRepository | None = None,
        catalog_repo: CatalogRepository | None = None,
        ruleset_registry: RuleSetRegistry | None = None,
        content_loader: ContentPackLoader | None = None,
        story_service: StoryService | None = None,
        story_generator_service: StoryGeneratorService | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.profile_repo = profile_repo or ProfileRepository()
        self.catalog_repo = catalog_repo or CatalogRepository()
        self.story_service = story_service or StoryService()
        self.story_generator_service = (
            story_generator_service or StoryGeneratorService()
        )
        self.ruleset_registry = ruleset_registry or default_registry()
        self.content_loader = content_loader or ContentPackLoader()

    VALID_STORY_INJECTIONS = {"none", "story_agent", "kp"}

    @classmethod
    def default_story_injection(
        cls,
        session: Session,
        *,
        character_id: int | None,
        character_spec: dict[str, Any] | None,
        dm_mode: bool,
    ) -> str:
        """按角色来源与房间主持模式计算默认的背景/暗线提交方式。

        - 显式传入 none/story_agent/kp 时以玩家选择为准；
        - retained（赛后保留角色，唯一产生途径）默认不注入；
        - 角色中心创建（lobby）与准备阶段创建（room）默认注入；
        - 默认目标：AI 主持提交给对局主持 Agent（story_agent 兼容值），人类 KP 模式提交给 KP。
        """
        requested = str(
            (character_spec or {}).get("story_injection") or ""
        ).strip().lower()
        if requested in cls.VALID_STORY_INJECTIONS:
            return requested
        origin = ""
        if character_id:
            character = session.get(Character, int(character_id))
            origin = str(character.origin or "") if character is not None else ""
        if origin == "retained":
            return "none"
        return "kp" if dm_mode else "story_agent"

    @staticmethod
    def _with_story_injection(
        spec: dict[str, Any] | None, story_injection: str
    ) -> dict[str, Any]:
        result = dict(spec or {"source": "pregen"})
        result["story_injection"] = story_injection
        return result

    def set_story_injection(
        self, room_id: int, profile_id: int, story_injection: str
    ) -> None:
        """准备阶段显式选择：是否向对局主持 Agent（story_agent）/人类 KP 提交角色背景与暗线。"""
        mode = str(story_injection or "").strip().lower()
        if mode not in self.VALID_STORY_INJECTIONS:
            raise GameError(
                "STORY_INJECTION_INVALID",
                "story_injection 必须是 none / story_agent / kp",
                422,
            )
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能修改角色注入设置",
                    409,
                )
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
                raise GameError("ROOM_CHARACTER_MISSING", "还没有角色卡", 409)
            before = room_character.story_injection
            room_character.story_injection = mode
            self.repo.append_event(
                session,
                room,
                "character.story_injection_changed",
                "system",
                "table",
                "system",
                None,
                {
                    "member_id": member.id,
                    "before": before,
                    "after": mode,
                },
            )

    def create_room(self, spec: RoomCreateSpec) -> int:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            profile = self.profile_repo.get_profile(session, spec.profile_id)
            if profile is None or profile.user_id != user.id:
                raise GameError(
                    "PROFILE_NOT_FOUND",
                    f"档案不存在或不属于当前账号：{spec.profile_id}",
                    404,
                )
            ensure_profile_mode(profile, spec.ruleset_id)

            if spec.ruleset_version is not None:
                record = self.catalog_repo.get_version(
                    session, spec.ruleset_id, spec.ruleset_version
                )
                if record is None:
                    raise GameError(
                        "RULESET_VERSION_NOT_SUPPORTED",
                        f"规则版本不存在：{spec.ruleset_id}@{spec.ruleset_version}",
                        404,
                    )
            version = spec.ruleset_version or self._default_version(
                session, spec.ruleset_id
            )
            ruleset = self.ruleset_registry.resolve(spec.ruleset_id, version)
            pack = self.content_loader.get(
                spec.content_pack_id, spec.content_pack_version
            )
            self._check_pack_compatible(pack, spec.ruleset_id, version)
            preset_module = (
                self._module(pack, spec.module_id) if spec.module_id else None
            )
            full_preset = bool(
                preset_module and preset_module.preset_tier == "full"
            )
            if full_preset:
                # 完全预设：固定角色阵容，房间策略锁定为不允许中途加入/自带卡。
                spec = replace(
                    spec,
                    allow_late_join=False,
                    allow_custom_character=False,
                )
            if spec.dm_mode:
                # GM 模式：房主没有自己的角色，也不解析/创建任何角色卡。
                sheet, character_id = {}, None
            else:
                sheet, character_id = self._resolve_character(
                    session,
                    user,
                    profile,
                    spec.character,
                    pack,
                    ruleset,
                    version,
                    requested_ruleset_id=spec.ruleset_id,
                    allow_custom=spec.allow_custom_character,
                    module_id=spec.module_id,
                )
            if preset_module is not None:
                module = preset_module
                story_source = "preset"
            else:
                generated = self.story_generator_service.generate_draft(
                    ruleset_id=spec.ruleset_id,
                    ruleset_version=version,
                    character_schema_version=(
                        ruleset.descriptor.character_schema_version
                    ),
                    tags=spec.tags,
                    difficulty=spec.difficulty,
                    duration_min=spec.time_target_min or 30,
                    title=spec.title,
                    adventure=spec.adventure,
                    character=sheet,
                )
                module = ModuleData(
                    id=generated["id"],
                    title=generated["title"],
                    schema_version=generated.get("schema_version", "1.0"),
                    path="",
                    duration_min=int(generated["duration"]["target_min"]),
                    players=dict(generated["players"]),
                    content_rating=generated.get("content_rating", "teen"),
                    data=generated,
                    mock_script=generated.get("mock_script"),
                    summary={
                        "id": generated["id"],
                        "title": generated["title"],
                        "premise": generated["premise"],
                        "duration_min": generated["duration"]["target_min"],
                        "players": generated["players"],
                        "content_rating": generated.get("content_rating", "teen"),
                        "genre": generated.get("genre", ""),
                        "tone": generated.get("tone", ""),
                        "difficulty": generated.get("difficulty", spec.difficulty),
                    },
                )
                story_source = "generated"

            run_report = ruleset.validate_run_sheet(module.data, pack=pack)
            if not run_report.ok:
                raise GameError(
                    "RUN_SHEET_INVALID",
                    "; ".join(issue.message for issue in run_report.issues),
                    422,
                )
            if not spec.dm_mode:
                char_report = ruleset.validate_character(sheet, pack=pack)
                if not char_report.ok:
                    raise GameError(
                        "CHARACTER_SCHEMA_INVALID",
                        "; ".join(issue.message for issue in char_report.issues),
                        422,
                    )
                sheet = char_report.normalized or sheet

            # 测试阶段房间上限：保留最新 N-1 个，给即将创建的房间留位置。
            limit = settings.test_room_limit
            if limit > 0:
                self.repo.prune_owned_rooms(session, profile.id, keep=max(0, limit - 1))

            story_injection = self.default_story_injection(
                session,
                character_id=character_id,
                character_spec=spec.character,
                dm_mode=spec.dm_mode,
            )
            room = self._create_rows(
                session,
                user_id=user.id,
                profile=profile,
                spec=spec,
                version=version,
                ruleset=ruleset,
                pack=pack,
                module=module,
                sheet=sheet,
                character_id=character_id,
                story_source=story_source,
                story_injection=story_injection,
            )
            return room.id

    def join_room(
        self,
        room_id: int,
        profile_id: int,
        character_spec: dict[str, Any] | None = None,
    ) -> int:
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
            ensure_profile_mode(profile, room.ruleset_id)
            existing = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile.id,
                )
            )
            # 幂等：刷新后大厅按钮或历史页面重复加入时，直接回到该房间，
            # 不再抛出 ALREADY_MEMBER/LATE_JOIN_CLOSED 让前端看起来“点击没反应”。
            if existing is not None:
                return room.id
            if room.status == "playing":
                if not room.allow_late_join:
                    raise GameError(
                        "LATE_JOIN_CLOSED",
                        "这个房间不允许中途加入",
                        409,
                    )
            elif room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能加入",
                    409,
                )
            members = list(
                session.scalars(
                    select(RoomMember).where(RoomMember.room_id == room.id)
                ).all()
            )
            # 房主主持人（role=gm）是独立主持层，不占普通玩家席位。
            player_count = sum(1 for item in members if item.role != "gm")
            if player_count >= room.max_players:
                raise GameError("ROOM_FULL", "房间人数已满", 409)

            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            if not room.content_pack_id:
                raise GameError("ROOM_STATE_INVALID", "房间缺少内容包", 409)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            sheet: dict[str, Any] = {}
            character_id = None
            story_injection = "story_agent"
            # GM 模式：PR 加入时先不自动装备预制卡，等玩家自己选角/车卡。
            if not room.dm_mode:
                effective_character_spec = character_spec or {"source": "pregen"}
                sheet, character_id = self._resolve_character(
                    session,
                    user,
                    profile,
                    effective_character_spec,
                    pack,
                    ruleset,
                    version,
                    requested_ruleset_id=room.ruleset_id,
                    allow_custom=room.allow_custom_character,
                    module_id=room.module_id,
                )
                story_injection = self.default_story_injection(
                    session,
                    character_id=character_id,
                    character_spec=effective_character_spec,
                    dm_mode=room.dm_mode,
                )
                report = ruleset.validate_character(sheet, pack=pack)
                if not report.ok:
                    raise GameError(
                        "CHARACTER_SCHEMA_INVALID",
                        "; ".join(issue.message for issue in report.issues),
                        422,
                    )
                sheet = report.normalized or sheet

            seat_no = max((member.seat_no for member in members), default=0) + 1
            member = RoomMember(
                room_id=room.id,
                user_id=user.id,
                profile_id=profile.id,
                role="player",
                is_ai=False,
                seat_no=seat_no,
                ready=False,
                status="joined",
            )
            session.add(member)
            session.flush()
            if not room.dm_mode:
                session.add(
                    RoomCharacter(
                        room_id=room.id,
                        member_id=member.id,
                        character_id=character_id,
                        ruleset_id=room.ruleset_id,
                        ruleset_version=version,
                        schema_version=room.character_schema_version,
                        content_pack_id=room.content_pack_id,
                        content_pack_version=room.content_pack_version,
                        snapshot_json=copy.deepcopy(sheet),
                        state_json=copy.deepcopy(sheet),
                        story_injection=story_injection,
                        snapshot_locked_at=utcnow(),
                        approval_status="approved",
                    )
                )
                self._sync_character_inventory_items(session, room, member, sheet)
                scene = session.scalar(
                    select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
                )
                if scene is not None:
                    scene_json = dict(scene.scene_json)
                    tokens = list(scene_json.get("tokens", []))
                    zones = scene_json.get("zones", [])
                    start_zone = next(
                        (zone["id"] for zone in zones if zone.get("visible", True)),
                        "entrance",
                    )
                    tokens.append(
                        {
                            "id": f"player_{member.id}",
                            "name": str(sheet.get("name", "玩家")),
                            "position": start_zone,
                            "visible": True,
                        }
                    )
                    scene_json["tokens"] = tokens
                    self.repo.update_scene(session, scene, scene_json)

            self.repo.append_event(
                session,
                room,
                "member.joined",
                "system",
                "table",
                "system",
                None,
                {
                    "member_id": member.id,
                    "profile_id": profile.id,
                    "seat_no": seat_no,
                },
            )
            return room.id

    def _room_characters(self, session, room: Room) -> list[tuple[Any, dict[str, Any]]]:
        rows = list(
            session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all()
        )
        return [
            (row, dict(row.state_json or row.snapshot_json or {}))
            for row in rows
        ]

    def _assert_name_available(
        self, session, room: Room, name: str, *, exclude_member_id: int | None = None
    ) -> None:
        target = str(name or "").strip()
        if not target:
            return
        for row, sheet in self._room_characters(session, room):
            if exclude_member_id is not None and row.member_id == exclude_member_id:
                continue
            if str(sheet.get("name") or "").strip() == target:
                raise GameError(
                    "CHARACTER_DUPLICATED",
                    f"角色「{target}」已经被其他玩家选择，请更换角色",
                    409,
                )

    def _validate_room_composition(
        self,
        session,
        room: Room,
        *,
        include_member_id: int | None = None,
    ) -> None:
        """准备前校验：预设只允许本模组角色；非预设只查准备者姓名重复。"""
        members = list(
            session.scalars(
                select(RoomMember).where(RoomMember.room_id == room.id)
            ).all()
        )
        ready_ids = {member.id for member in members if member.ready}
        if include_member_id is not None:
            ready_ids.add(include_member_id)
        characters = self._room_characters(session, room)
        story_source = str((room.state_json or {}).get("story_source") or "")
        preset_room = bool(
            room.module_id
            and not str(room.module_id).startswith("generated_")
            and story_source != "generated"
        )
        seen: dict[str, int] = {}
        for row, sheet in characters:
            # 预设房间检查全体；非预设只检查已经准备/正在准备的玩家。
            if not preset_room and row.member_id not in ready_ids:
                continue
            name = str(sheet.get("name") or "").strip()
            if not name:
                continue
            if name in seen:
                raise GameError(
                    "CHARACTER_DUPLICATED",
                    f"角色重复：「{name}」被多名玩家选择，请更换角色后再准备",
                    409,
                )
            seen[name] = row.member_id
        if not preset_room:
            return
        pack = self.content_loader.get(
            room.content_pack_id, room.content_pack_version
        )
        # 半预设允许玩家自建/自带角色，不再强制全员使用本模组预设角色；
        # 只有完全预设才要求所有人都是本故事预设角色。
        if self._module_preset_tier(pack, room.module_id) != "full":
            return
        module_pregens = {
            str(key)
            for key, item in pack.pregens.items()
            if not item.module_ids or room.module_id in item.module_ids
        }
        for row, sheet in characters:
            pregen_id = str(sheet.get("_pregen_id") or "")
            if pregen_id not in module_pregens:
                name = str(sheet.get("name") or "未知角色")
                raise GameError(
                    "PRESET_CHARACTER_REQUIRED",
                    f"预设故事只能使用本故事的预设角色；「{name}」不是合法预设角色",
                    409,
                )

    def set_ready(self, room_id: int, profile_id: int, ready: bool) -> dict[str, Any]:
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能准备",
                    409,
                )
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile_id,
                )
            )
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if ready:
                self._validate_room_composition(
                    session, room, include_member_id=member.id
                )
            if room.dm_mode and ready:
                room_character = session.scalar(
                    select(RoomCharacter).where(
                        RoomCharacter.room_id == room.id,
                        RoomCharacter.member_id == member.id,
                    )
                )
                if (
                    room_character is None
                    or room_character.approval_status != "approved"
                ):
                    raise GameError(
                        "APPROVAL_REQUIRED",
                        f"角色卡尚未被 {master_label_for_ruleset(room.ruleset_id)} 批准，不能准备",
                        409,
                    )
            member.ready = bool(ready)
            self.repo.append_event(
                session,
                room,
                "member.ready",
                "system",
                "table",
                "system",
                None,
                {"member_id": member.id, "ready": member.ready},
            )
            result = {"member_id": member.id, "ready": member.ready}
        if ready:
            # 等待阶段后台预生成正式故事；触发失败不影响“已准备”本身。
            try:
                from app.application.game_service import GameService

                GameService().maybe_prefetch_generated_story(room_id)
            except Exception:
                pass
        return result

    def _sync_character_inventory_items(
        self,
        session: Session,
        room: Room,
        member: RoomMember,
        sheet: dict[str, Any],
    ) -> None:
        """把角色卡里的随身物品落到个人背包，角色卡不再单开物品列表。"""
        if not bool((room.run_sheet_json or {}).get("inventory_as_items")):
            return
        profile_id = member.profile_id
        if profile_id is None:
            return
        inventory = [
            str(item).strip()
            for item in (sheet.get("inventory") or [])
            if str(item).strip()
        ]
        existing = list(
            session.scalars(
                select(ItemInstance).where(
                    ItemInstance.room_id == room.id,
                    ItemInstance.owner_profile_id == profile_id,
                    ItemInstance.source_type == "character_inventory",
                )
            ).all()
        )
        existing_by_name = {item.name: item for item in existing}
        for item in existing:
            if item.status == "active" and item.name not in inventory:
                self.repo.update_item(session, item, status="discarded")
        source_id = str(sheet.get("_pregen_id") or "character")
        clue_by_item = {
            str(clue.get("requires_item")): str(clue.get("id"))
            for clue in ((room.run_sheet_json or {}).get("clues") or [])
            if isinstance(clue, dict) and clue.get("requires_item") and clue.get("id")
        }
        for name in inventory:
            clue_id = clue_by_item.get(name)
            item = existing_by_name.get(name)
            if item is not None and item.status == "active":
                self.repo.update_item(
                    session, item, source_id=source_id, clue_id=clue_id
                )
                continue
            self.repo.create_item(
                session,
                room,
                owner_profile_id=profile_id,
                container="personal",
                item_type="session_item",
                name=name,
                description="角色随身物品",
                uses_remaining=None,
                effects=[],
                visibility=f"player:{profile_id}",
                node_id=None,
                clue_id=clue_id,
                source_type="character_inventory",
                source_id=source_id,
            )

    def _ai_pregen_sheet(
        self,
        room: Room,
        pack: ContentPack,
        character: dict[str, Any] | None,
        used_names: set[str] | None = None,
        allow_duplicate: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """解析 AI 玩家要扮演的预设角色；返回 (角色卡, 是否显式指定)。"""
        spec = dict(character or {})
        source = str(spec.get("source") or "pregen")
        if source != "pregen":
            raise GameError(
                "CHARACTER_SOURCE_INVALID",
                "AI 玩家只能使用当前故事提供的预设角色",
                422,
            )
        used = {str(item) for item in (used_names or set())}
        candidates = [
            (key, item)
            for key, item in pack.pregens.items()
            if not room.module_id or room.module_id in item.module_ids
        ] or list(pack.pregens.items())
        pregen_id = str(spec.get("id") or "").strip()
        explicit = bool(pregen_id)
        if not pregen_id:
            pregen_id = next(
                (
                    key
                    for key, item in candidates
                    if str(item.sheet.get("name") or "") not in used
                ),
                "",
            )
            if not pregen_id and allow_duplicate and candidates:
                pregen_id = candidates[0][0]
            if not pregen_id:
                raise GameError(
                    "CHARACTER_ALREADY_TAKEN",
                    "当前故事没有可用的预设角色；请先移除或更换已有角色",
                    409,
                )
        pregen = pack.pregens.get(pregen_id) if pregen_id else None
        if pregen is None:
            raise GameError("CHARACTER_NOT_FOUND", f"预制卡不存在：{pregen_id}", 404)
        if (
            room.module_id
            and not str(room.module_id).startswith("generated_")
            and pregen.module_ids
            and room.module_id not in pregen.module_ids
        ):
            raise GameError("CHARACTER_NOT_FOUND", "这张预制卡不属于当前故事", 404)
        name = str(pregen.sheet.get("name") or "")
        if name and name in used and not allow_duplicate:
            raise GameError(
                "CHARACTER_ALREADY_TAKEN",
                f"「{name}」已经在队伍里，预设角色不能重复",
                409,
            )
        sheet = copy.deepcopy(pregen.sheet)
        sheet["_pregen_id"] = pregen_id
        return sheet, explicit

    def add_ai_member(
        self,
        room_id: int,
        profile_id: int,
        name: str | None = None,
        character: dict[str, Any] | None = None,
    ) -> int:
        """房主在准备环节添加一个 AI 玩家座位。

        P0 只创建成员、角色快照与地图 token，不接行动 Agent；
        后续再把 AI 行动接到同一会员/角色链路上。
        """
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.host_profile_id != profile_id:
                raise GameError("NOT_HOST", "只有房主可以添加 AI 玩家", 403)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能添加 AI 玩家",
                    409,
                )
            members = list(
                session.scalars(
                    select(RoomMember).where(RoomMember.room_id == room.id)
                ).all()
            )
            # 房主主持人（role=gm）是独立主持层，不占普通玩家席位。
            player_count = sum(1 for item in members if item.role != "gm")
            if player_count >= room.max_players:
                raise GameError("ROOM_FULL", "房间人数已满", 409)

            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            # 预设房间禁止重复角色：收集当前所有角色名。
            existing_characters = list(
                session.scalars(
                    select(RoomCharacter).where(RoomCharacter.room_id == room.id)
                ).all()
            )
            used_names = {
                str((item.state_json or {}).get("name") or "")
                for item in existing_characters
            }
            used_names.discard("")
            sheet, explicit_pregen = self._ai_pregen_sheet(
                room,
                pack,
                character,
                used_names=used_names,
                allow_duplicate=bool(name),
            )
            # 始终使用角色本名；不再生成“AI 调查员”之类破坏氛围的称呼。
            if name:
                sheet["name"] = name

            seat_no = max((member.seat_no for member in members), default=0) + 1
            member = RoomMember(
                room_id=room.id,
                user_id=None,
                profile_id=None,
                role="player",
                is_ai=True,
                seat_no=seat_no,
                ready=True,
                status="joined",
            )
            session.add(member)
            session.flush()
            session.add(
                RoomCharacter(
                    room_id=room.id,
                    member_id=member.id,
                    character_id=None,
                    ruleset_id=room.ruleset_id,
                    ruleset_version=version,
                    schema_version=room.character_schema_version,
                    content_pack_id=room.content_pack_id,
                    content_pack_version=room.content_pack_version,
                    snapshot_json=copy.deepcopy(sheet),
                    state_json=copy.deepcopy(sheet),
                    story_injection="story_agent",
                    snapshot_locked_at=utcnow(),
                    approval_status="approved",
                )
            )
            scene = session.scalar(
                select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
            )
            if scene is not None:
                scene_json = dict(scene.scene_json)
                zones = scene_json.get("zones", [])
                start_zone = next(
                    (zone["id"] for zone in zones if zone.get("visible", True)),
                    "entrance",
                )
                tokens = list(scene_json.get("tokens", []))
                tokens.append(
                    {
                        "id": f"player_{member.id}",
                        "name": sheet["name"],
                        "position": start_zone,
                        "visible": True,
                    }
                )
                scene_json["tokens"] = tokens
                self.repo.update_scene(session, scene, scene_json)

            self.repo.append_event(
                session,
                room,
                "member.joined",
                "system",
                "table",
                "system",
                None,
                {
                    "member_id": member.id,
                    "profile_id": None,
                    "seat_no": seat_no,
                    "is_ai": True,
                    "name": sheet["name"],
                },
            )
            # 加入 AI 座位即开启该房间的自主轮转；旧房间不会默认被 worker 扫到。
            state = dict(room.state_json or {})
            state["ai_autoplay"] = True
            self.repo.update_state(session, room, state)
            return member.id

    def update_ai_member_character(
        self,
        room_id: int,
        profile_id: int,
        member_id: int,
        character: dict[str, Any],
    ) -> None:
        """房主在准备阶段更换 AI 玩家扮演的预设角色。"""
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.host_profile_id != profile_id:
                raise GameError("NOT_HOST", "只有房主可以修改 AI 玩家的角色", 403)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能修改 AI 玩家角色",
                    409,
                )
            member = session.get(RoomMember, member_id)
            if member is None or member.room_id != room.id or not member.is_ai:
                raise GameError("MEMBER_NOT_FOUND", "找不到该 AI 玩家", 404)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            existing_characters = list(
                session.scalars(
                    select(RoomCharacter).where(RoomCharacter.room_id == room.id)
                ).all()
            )
            used_names = {
                str((item.state_json or {}).get("name") or "")
                for item in existing_characters
                if item.member_id != member.id
            }
            used_names.discard("")
            sheet, _explicit = self._ai_pregen_sheet(
                room, pack, character, used_names=used_names
            )
            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            report = ruleset.validate_character(sheet, pack=pack)
            if not report.ok:
                raise GameError(
                    "CHARACTER_SCHEMA_INVALID",
                    "; ".join(issue.message for issue in report.issues),
                    422,
                )
            sheet = report.normalized or sheet
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                raise GameError("ROOM_STATE_INVALID", "AI 玩家缺少角色卡", 409)
            room_character.snapshot_json = copy.deepcopy(sheet)
            room_character.state_json = copy.deepcopy(sheet)
            room_character.story_injection = "story_agent"
            room_character.snapshot_locked_at = utcnow()
            room_character.approval_status = "approved"
            # 地图 token 跟着角色名更新，避免场上还显示旧名字。
            scene = session.scalar(
                select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
            )
            if scene is not None:
                scene_json = dict(scene.scene_json)
                tokens = list(scene_json.get("tokens", []))
                for token in tokens:
                    if token.get("id") == f"player_{member.id}":
                        token["name"] = str(sheet.get("name") or "AI")
                scene_json["tokens"] = tokens
                self.repo.update_scene(session, scene, scene_json)
            self.repo.append_event(
                session,
                room,
                "member.character_changed",
                "system",
                "table",
                "system",
                None,
                {
                    "member_id": member.id,
                    "is_ai": True,
                    "name": str(sheet.get("name") or "AI"),
                },
            )

    def remove_ai_member(self, room_id: int, profile_id: int, member_id: int) -> None:
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.host_profile_id != profile_id:
                raise GameError("NOT_HOST", "只有房主可以移除 AI 玩家", 403)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能移除 AI 玩家",
                    409,
                )
            member = session.get(RoomMember, member_id)
            if member is None or member.room_id != room.id or not member.is_ai:
                raise GameError("MEMBER_NOT_FOUND", "AI 成员不存在", 404)
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is not None:
                session.delete(room_character)
            scene = session.scalar(
                select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
            )
            if scene is not None:
                scene_json = dict(scene.scene_json)
                token_id = f"player_{member.id}"
                scene_json["tokens"] = [
                    token
                    for token in scene_json.get("tokens", [])
                    if token.get("id") != token_id
                ]
                self.repo.update_scene(session, scene, scene_json)
            session.delete(member)
            self.repo.append_event(
                session,
                room,
                "member.left",
                "system",
                "table",
                "system",
                None,
                {"member_id": member_id, "is_ai": True},
            )

    def set_room_character(
        self,
        room_id: int,
        profile_id: int,
        character_spec: dict[str, Any] | None,
    ) -> int:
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
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能换卡",
                    409,
                )
            member = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == profile.id,
                )
            )
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            effective_character_spec = character_spec or {"source": "pregen"}
            sheet, character_id = self._resolve_character(
                session,
                user,
                profile,
                effective_character_spec,
                pack,
                ruleset,
                version,
                requested_ruleset_id=room.ruleset_id,
                allow_custom=room.allow_custom_character,
                module_id=room.module_id,
            )
            story_injection = self.default_story_injection(
                session,
                character_id=character_id,
                character_spec=effective_character_spec,
                dm_mode=room.dm_mode,
            )
            report = ruleset.validate_character(sheet, pack=pack)
            if not report.ok:
                raise GameError(
                    "CHARACTER_SCHEMA_INVALID",
                    "; ".join(issue.message for issue in report.issues),
                    422,
                )
            sheet = report.normalized or sheet
            # 预设角色在队伍里必须唯一：主持人换卡也要和 AI 换角走同一套校验，
            # 否则可以出现两个成员同时扮演同一张预设卡。
            if sheet.get("_pregen_id"):
                pregen_name = str(sheet.get("name") or "").strip()
                if pregen_name:
                    used_names = {
                        str((item.state_json or {}).get("name") or "")
                        for item in session.scalars(
                            select(RoomCharacter).where(
                                RoomCharacter.room_id == room.id
                            )
                        ).all()
                        if item.member_id != member.id
                    }
                    if pregen_name in used_names:
                        raise GameError(
                            "CHARACTER_ALREADY_TAKEN",
                            f"「{pregen_name}」已经在队伍里，预设角色不能重复",
                            409,
                        )
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                room_character = RoomCharacter(
                    room_id=room.id,
                    member_id=member.id,
                    character_id=character_id,
                    ruleset_id=room.ruleset_id,
                    ruleset_version=version,
                    schema_version=room.character_schema_version,
                    content_pack_id=room.content_pack_id,
                    content_pack_version=room.content_pack_version,
                    snapshot_json=copy.deepcopy(sheet),
                    state_json=copy.deepcopy(sheet),
                    story_injection=story_injection,
                    snapshot_locked_at=utcnow(),
                    approval_status="pending" if room.dm_mode else "approved",
                )
                session.add(room_character)
            else:
                room_character.character_id = character_id
                room_character.snapshot_json = copy.deepcopy(sheet)
                room_character.state_json = copy.deepcopy(sheet)
                room_character.story_injection = story_injection
                room_character.snapshot_locked_at = utcnow()
            self._sync_character_inventory_items(session, room, member, sheet)
            scene = session.scalar(
                select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
            )
            if scene is not None:
                scene_json = dict(scene.scene_json)
                token_ids = {
                    f"player_{member.id}",
                    "player" if member.role == "host" else "",
                }
                for token in scene_json.get("tokens", []):
                    if token.get("id") in token_ids:
                        token["name"] = str(sheet.get("name", "玩家"))
                self.repo.update_scene(session, scene, scene_json)
            self.repo.append_event(
                session,
                room,
                "character.submitted",
                "system",
                "table",
                "system",
                None,
                {
                    "member_id": member.id,
                    "character_id": character_id,
                    "name": sheet.get("name", ""),
                },
            )
            return room.id

    def _default_version(self, session: Session, ruleset_id: str) -> str:
        record = self.catalog_repo.get_default_version(session, ruleset_id)
        if record is None:
            raise GameError(
                "RULESET_VERSION_NOT_SUPPORTED",
                f"规则系统没有默认版本：{ruleset_id}",
                404,
            )
        return record.version

    def _check_pack_compatible(
        self, pack: ContentPack, ruleset_id: str, version: str
    ) -> None:
        if pack.ruleset_id != ruleset_id:
            raise GameError(
                "CONTENT_PACK_INVALID",
                f"内容包 {pack.id} 属于 {pack.ruleset_id}，不能用于 {ruleset_id}",
                422,
            )
        if version not in pack.supported_versions:
            raise GameError(
                "RULESET_VERSION_NOT_SUPPORTED",
                f"内容包 {pack.id} 不支持规则版本 {ruleset_id}@{version}",
                422,
            )

    def _module(self, pack: ContentPack, module_id: str) -> ModuleData:
        if module_id not in pack.modules:
            raise GameError(
                "MODULE_NOT_FOUND",
                f"内容包 {pack.id} 不存在模组：{module_id}",
                404,
            )
        return pack.modules[module_id]

    def _module_preset_tier(
        self, pack: ContentPack, module_id: str | None
    ) -> str:
        if not module_id or str(module_id).startswith("generated_"):
            return ""
        module = pack.modules.get(module_id)
        return module.preset_tier if module is not None else ""

    def _resolve_character(
        self,
        session: Session,
        user,
        profile: Profile,
        character_spec: dict[str, Any] | None,
        pack: ContentPack,
        ruleset: RuleSet,
        version: str,
        *,
        requested_ruleset_id: str,
        allow_custom: bool = True,
        module_id: str | None = None,
    ) -> tuple[dict[str, Any], int | None]:
        spec = dict(character_spec or {})
        source = str(spec.get("source") or "pregen")
        if (
            self._module_preset_tier(pack, module_id) == "full"
            and source != "pregen"
        ):
            raise GameError(
                "PRESET_CHARACTER_REQUIRED",
                "完全预设故事只能使用本故事的预设角色，不能新建或带入其他角色",
                409,
            )

        if source == "pregen":
            pregen_id = spec.get("id")
            if not pregen_id:
                # 未指定时选当前模组的预制卡，而不是内容包里的第一张。
                pregen_id = next(
                    (
                        key
                        for key, item in pack.pregens.items()
                        if not module_id or module_id in item.module_ids
                    ),
                    next(iter(pack.pregens), None),
                )
            if not pregen_id or pregen_id not in pack.pregens:
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"预制卡不存在：{pregen_id}", 404
                )
            pregen = pack.pregens[pregen_id]
            if (
                module_id
                and not str(module_id).startswith("generated_")
                and pregen.module_ids
                and module_id not in pregen.module_ids
            ):
                raise GameError(
                    "CHARACTER_NOT_FOUND",
                    "这张预制卡不属于当前故事",
                    404,
                )
            sheet = copy.deepcopy(pregen.sheet)
            sheet["_pregen_id"] = str(pregen_id)
            return sheet, None

        if source == "library":
            character_id = spec.get("character_id")
            character = (
                session.get(Character, int(character_id))
                if character_id is not None
                else None
            )
            if character is None or character.profile_id != profile.id:
                raise GameError(
                    "CHARACTER_NOT_FOUND", f"角色不存在：{character_id}", 404
                )
            if character.status in {"dead", "permanent_madness", "retired"}:
                raise GameError(
                    "CHARACTER_UNAVAILABLE",
                    f"角色状态为 {character.status}，不能进入新冒险",
                    409,
                )
            # “不允许自带卡”只禁止从角色库带入外部角色；
            # 房间内新建（origin=room）仍然允许。
            if not allow_custom and character.origin != "room":
                raise GameError(
                    "CHARACTER_POLICY",
                    "这个房间不允许自带角色；只能在房间内新建角色",
                    409,
                )
            allowed_rulesets = {ruleset.descriptor.id, requested_ruleset_id}
            if character.ruleset_id not in allowed_rulesets or (
                character.ruleset_version and character.ruleset_version != version
            ):
                raise GameError(
                    "CHARACTER_RULESET_MISMATCH",
                    "角色卡与房间规则版本不一致",
                    422,
                )
            return copy.deepcopy(character.sheet_json), character.id

        if source == "inline":
            sheet = copy.deepcopy(spec.get("sheet") or {})
            character = Character(
                owner_id=user.id,
                profile_id=profile.id,
                ruleset_id=ruleset.descriptor.id,
                ruleset_version=version,
                schema_version=ruleset.descriptor.character_schema_version,
                content_pack_id=pack.id,
                content_pack_version=pack.version,
                name=str(sheet.get("name", "未命名角色")),
                sheet_json=sheet,
                origin="room",
                tags_json=[],
                status="active",
                version=1,
            )
            session.add(character)
            session.flush()
            return sheet, character.id

        raise GameError(
            "CHARACTER_SOURCE_INVALID",
            f"不支持的角色来源：{source}",
            422,
        )

    def _create_rows(
        self,
        session: Session,
        *,
        user_id: int,
        profile: Profile,
        spec: RoomCreateSpec,
        version: str,
        ruleset: RuleSet,
        pack: ContentPack,
        module: ModuleData,
        sheet: dict[str, Any],
        character_id: int | None,
        story_source: str,
        story_injection: str = "story_agent",
    ) -> Room:
        code = self._room_code(session)
        # 预设模组只作为模板；每个房间实例化独立故事与细节。
        story_data = self.story_service.instantiate(module.data)
        # StoryBlueprint v1：阶段化 SSOT；经分层流水线生成并记录阶段 trace。
        story_data["blueprint"] = StoryPipelineService().run(
            run_sheet=story_data,
            source=story_source,
            status="approved" if story_source == "preset" else "draft",
        )
        scene_json = story_data.get("scene") or {}
        players = module.players or {"min": 1, "recommended": 1, "max": 4}
        title = spec.title or module.title
        state = ruleset.initial_state(story_data)
        # 世界时钟必须有明确初始值，避免后台 tick 前/覆盖后变成 null。
        state.setdefault("world_clock_min", 0)
        state["story_instance_id"] = story_data["instance"]["id"]
        # tags 保留给大厅匹配/筛选；story_tags 才进入预设或生成故事的上下文。
        state["tags"] = list(spec.tags)
        state["story_tags"] = [] if story_source == "preset" else list(spec.tags)
        state["story_source"] = story_source
        # 玩家冒险设想进入 GM 上下文；标签只作参考，文字优先级更高。
        # 统一截断口径见 app/domain/story_inputs.py：房间保存 1000 字。
        state["adventure_prompt"] = clip_adventure(
            spec.adventure, limit=ADVENTURE_STORAGE_MAX_CHARS
        )
        state["story_stage"] = "draft" if story_source == "generated" else "final"
        if spec.story_pipeline_llm is not None:
            state["story_pipeline_llm"] = bool(spec.story_pipeline_llm)
        state["gm_mode"] = bool(spec.dm_mode)
        skip_story_prep = should_skip_story_prep(story_source, bool(spec.dm_mode))
        state["story_prep_skipped"] = skip_story_prep
        # 人类 KP 房间通常在故事确认后再按原设置发布；
        # 预设故事 + 房主主持人没有筹备环节，直接按创建时可见性发布。
        state["published"] = (not spec.dm_mode) or skip_story_prep
        state["target_visibility"] = (
            spec.visibility if spec.dm_mode and not skip_story_prep else None
        )
        if not skip_story_prep:
            state["story_brief"] = ""
        # 卡关提示计时：节点推进后重置；时间与轮次同时满足才提示。
        state["last_progress_at"] = time.time()
        state["turns_since_progress"] = 0
        state["last_hint_at"] = 0.0
        room = Room(
            code=code,
            title=title,
            host_id=user_id,
            status="lobby",
            dm_mode=bool(spec.dm_mode),
            difficulty=spec.difficulty,
            ruleset_id=spec.ruleset_id,
            ruleset_version=version,
            character_schema_version=ruleset.descriptor.character_schema_version,
            content_pack_id=pack.id,
            content_pack_version=pack.version,
            module_id=module.id,
            host_profile_id=profile.id,
            min_players=int(players.get("min", 1)),
            recommended_players=int(players.get("recommended", 1)),
            max_players=int(players.get("max", 4)),
            time_target_min=int(spec.time_target_min or module.duration_min or 30),
            visibility=(
                "private"
                if spec.dm_mode and not skip_story_prep
                else spec.visibility
            ),
            allow_late_join=spec.allow_late_join,
            allow_custom_character=spec.allow_custom_character,
            tags_json=list(spec.tags),
            story_source=story_source,
            run_sheet_json=story_data,
            state_json=state,
            last_event_seq=0,
            updated_at=utcnow(),
        )
        session.add(room)
        session.flush()

        member = RoomMember(
            room_id=room.id,
            user_id=user_id,
            profile_id=profile.id,
            role="gm" if spec.dm_mode else "host",
            is_ai=False,
            seat_no=1,
            ready=True,
            status="joined",
        )
        session.add(member)
        session.flush()

        # GM 模式房主是 GM，不占玩家角色位；角色由 PR 自行选择/创建。
        if not spec.dm_mode:
            session.add(
                RoomCharacter(
                    room_id=room.id,
                    member_id=member.id,
                    character_id=character_id,
                    ruleset_id=spec.ruleset_id,
                    ruleset_version=version,
                    schema_version=ruleset.descriptor.character_schema_version,
                    content_pack_id=pack.id,
                    content_pack_version=pack.version,
                    snapshot_json=copy.deepcopy(sheet),
                    state_json=copy.deepcopy(sheet),
                    story_injection=story_injection,
                    snapshot_locked_at=utcnow(),
                    approval_status="approved",
                )
            )
            self._sync_character_inventory_items(session, room, member, sheet)
        session.add(
            Scene(
                room_id=room.id,
                name=scene_json.get("name", module.title),
                map_mode=str(scene_json.get("map_mode", "zone")),
                external_id=scene_json.get("id"),
                scene_json=scene_json,
                version=1,
            )
        )
        self.repo.append_event(
            session,
            room,
            "room.created",
            "system",
            "system",
            "system",
            None,
            {
                "title": room.title,
                "code": room.code,
                "ruleset_id": spec.ruleset_id,
                "ruleset_version": version,
                "content_pack_id": pack.id,
                "module_id": module.id,
            },
        )
        return room

    def _room_code(self, session: Session) -> str:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        while session.scalar(select(Room).where(Room.code == code)):
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        return code
