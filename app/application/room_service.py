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
from app.application.title_agent_service import TITLE_PLACEHOLDER, TitleAgentService
from app.application.story_pipeline_service import StoryPipelineService
from app.config import settings
from app.domain.character_theme import ensure_theme_color, is_valid_theme_color
from app.domain.character_readiness import (
    PENDING_CHARACTER_LABEL,
    is_character_incomplete,
    is_pending_character_sheet,
    pending_placeholder_sheet,
)
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.play_mode import (
    VALID_STORY_INJECTIONS,
    normalize_play_mode,
    resolve_story_injection,
    room_play_mode,
)
from app.domain.preset_pool import build_preset_pool, preset_pool_ids
from app.domain.story_briefing import prep_synopsis_text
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
    # 玩法模式：调查 / 饰演；旧房间缺省按饰演兼容。
    play_mode: str = "roleplay"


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

    VALID_STORY_INJECTIONS = set(VALID_STORY_INJECTIONS)

    @classmethod
    def default_story_injection(
        cls,
        session: Session,
        *,
        character_id: int | None,
        character_spec: dict[str, Any] | None,
        dm_mode: bool,
        play_mode: str = "roleplay",
        kp_story_injection: str | None = None,
        is_preset_story: bool = False,
        is_preset_character: bool = False,
    ) -> str:
        """按玩法模式与房间主持模式计算默认的背景/暗线提交方式。

        规则（见 docs v6 计划第十节）：
        - 玩家不允许自行修改是否注入，character_spec 中的 story_injection 不再生效；
        - 人类 KP 的显式设置（kp_story_injection）优先级最高；
        - 调查模式默认不注入；
        - 预设故事不提供玩法模式选择，其中的非预设角色均视为调查员默认不注入，
          预设角色沿用饰演默认；赛后保留角色默认不注入；
        - 饰演模式默认注入（AI 主持交给主持 Agent，人类 KP 模式交给 KP）。
        """
        del character_spec  # 玩家侧不再允许覆盖注入策略
        origin = ""
        if character_id:
            character = session.get(Character, int(character_id))
            origin = str(character.origin or "") if character is not None else ""
        return resolve_story_injection(
            play_mode=play_mode,
            dm_mode=dm_mode,
            kp_story_injection=kp_story_injection,
            character_origin=origin,
            is_preset_story=is_preset_story,
            is_preset_character=is_preset_character,
        )

    @staticmethod
    def _room_story_source(room: Room) -> str:
        state = room.state_json if isinstance(room.state_json, dict) else {}
        return str(
            getattr(room, "story_source", None)
            or state.get("story_source")
            or "preset"
        )

    def _room_preset_pool(
        self, room: Room, pack: ContentPack | None = None
    ) -> list[dict[str, Any]]:
        """取当前房间独立的预设角色池快照。

        新房间在创建时写入 state_json.preset_character_pool；旧房间缺省时
        仅对预设故事按房间模组临时投影一次，生成式故事永远为空池。
        """
        state = room.state_json if isinstance(room.state_json, dict) else {}
        pool = state.get("preset_character_pool")
        if isinstance(pool, list):
            return copy.deepcopy(pool)
        if self._room_story_source(room) != "preset" or pack is None:
            return []
        return build_preset_pool(pack, room.module_id, "preset")

    @staticmethod
    def _sheet_is_pool_character(
        sheet: dict[str, Any] | None, pool: list[dict[str, Any]]
    ) -> bool:
        pregen_id = str((sheet or {}).get("_pregen_id") or "")
        return bool(pregen_id) and pregen_id in preset_pool_ids(pool)

    @staticmethod
    def _assign_unique_room_theme_color(
        session: Session,
        room: Room,
        sheet: dict[str, Any],
        *,
        exclude_member_id: int | None = None,
    ) -> str:
        """确保房间内不同角色的主题色不重复（必要时重新随机）。"""
        rows = session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all()
        used: set[str] = set()
        for row in rows:
            if exclude_member_id is not None and row.member_id == exclude_member_id:
                continue
            sheet_row = dict(row.state_json or row.snapshot_json or {})
            color = str(sheet_row.get("theme_color") or "").strip().lower()
            if is_valid_theme_color(color):
                used.add(color)
        color = ensure_theme_color(sheet, exclude=used)
        return color

    @staticmethod
    def _used_character_names(
        session: Session, room_id: int, *, exclude_member_id: int | None = None
    ) -> set[str]:
        rows = session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        ).all()
        names = {
            str((item.state_json or {}).get("name") or "").strip()
            for item in rows
            if exclude_member_id is None or item.member_id != exclude_member_id
        }
        names.discard("")
        return names

    def _room_character_name_taken(
        self,
        session: Session,
        room: Room,
        name: str,
        *,
        exclude_member_id: int | None = None,
        exclude_profile_id: int | None = None,
    ) -> bool:
        target = str(name or "").strip().casefold()
        if not target:
            return False
        names = self._used_character_names(
            session, room.id, exclude_member_id=exclude_member_id
        )
        if any(item.strip().casefold() == target for item in names):
            return True
        state = room.state_json if isinstance(room.state_json, dict) else {}
        sessions = state.get("character_agent_sessions")
        if isinstance(sessions, dict):
            for key, entry in sessions.items():
                if (
                    exclude_profile_id is not None
                    and str(key) == str(exclude_profile_id)
                ):
                    continue
                if not isinstance(entry, dict):
                    continue
                agent_sheet = entry.get("agent_sheet")
                if not isinstance(agent_sheet, dict):
                    continue
                existing = str(agent_sheet.get("name") or "").strip()
                if existing and existing.casefold() == target:
                    return True
        return False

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
        """人类 KP 设置全房间的角色背景/暗线注入策略。

        普通玩家不允许修改注入策略（后端直接拒绝）；只有人类 KP（房主主持人）
        可以覆盖房间内所有角色的注入方式，且优先级高于玩法模式默认值。
        """
        mode = str(story_injection or "").strip().lower()
        if mode != "default" and mode not in self.VALID_STORY_INJECTIONS:
            raise GameError(
                "STORY_INJECTION_INVALID",
                "story_injection 必须是 none / story_agent / kp / default",
                422,
            )
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if not room.dm_mode:
                raise GameError(
                    "STORY_INJECTION_FORBIDDEN",
                    "只有人类主持人可以修改角色背景/暗线注入策略",
                    403,
                )
            if room.host_profile_id != profile_id:
                raise GameError(
                    "STORY_INJECTION_FORBIDDEN",
                    "只有人类主持人可以修改角色背景/暗线注入策略",
                    403,
                )
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能修改角色注入设置",
                    409,
                )
            state = dict(room.state_json or {})
            before = str(state.get("kp_story_injection") or "")
            override = "" if mode == "default" else mode
            state["kp_story_injection"] = override
            self.repo.update_state(session, room, state)
            play_mode = room_play_mode(room)
            is_preset_story = self._room_story_source(room) == "preset"
            pack = None
            if room.content_pack_id:
                try:
                    pack = self.content_loader.get(
                        room.content_pack_id, room.content_pack_version
                    )
                except GameError:
                    pack = None
            changed_members: list[int] = []
            room_pool = self._room_preset_pool(room, pack)
            for room_character in session.scalars(
                select(RoomCharacter).where(RoomCharacter.room_id == room.id)
            ).all():
                if override:
                    resolved = override
                else:
                    origin = ""
                    if room_character.character_id:
                        character = session.get(
                            Character, int(room_character.character_id)
                        )
                        origin = (
                            str(character.origin or "")
                            if character is not None
                            else ""
                        )
                    sheet = (
                        room_character.state_json or room_character.snapshot_json or {}
                    )
                    resolved = resolve_story_injection(
                        play_mode=play_mode,
                        dm_mode=bool(room.dm_mode),
                        kp_story_injection="",
                        character_origin=origin,
                        is_preset_story=is_preset_story,
                        is_preset_character=self._sheet_is_pool_character(
                            sheet, room_pool
                        ),
                    )
                room_character.story_injection = resolved
                changed_members.append(int(room_character.member_id))
            self.repo.append_event(
                session,
                room,
                "room.story_injection_changed",
                "dm",
                "dm",
                "system",
                profile_id,
                {
                    "before": before,
                    "after": mode,
                    "member_ids": changed_members,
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
            story_source = "preset" if preset_module is not None else "generated"
            preset_pool = build_preset_pool(
                pack,
                preset_module.id if preset_module is not None else spec.module_id,
                story_source,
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
            elif story_source == "generated" and spec.character is None:
                # 生成式故事没有预设角色池：人类玩家默认加号待确认占位角色。
                sheet, character_id = pending_placeholder_sheet(), None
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
                    preset_pool=preset_pool,
                    story_source=story_source,
                )
            if preset_module is not None:
                module = preset_module
            else:
                play_mode = normalize_play_mode(spec.play_mode)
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
                    # 调查模式由 story_generator 剥离角色背景与钩子。
                    character=(
                        sheet
                        if play_mode == "roleplay"
                        and not is_pending_character_sheet(sheet)
                        else None
                    ),
                    play_mode=play_mode,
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
            if not spec.dm_mode and not is_pending_character_sheet(sheet):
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
                play_mode=(
                    "roleplay"
                    if story_source == "preset"
                    else normalize_play_mode(spec.play_mode)
                ),
                is_preset_story=(story_source == "preset"),
                is_preset_character=self._sheet_is_pool_character(
                    sheet, preset_pool
                ),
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
                preset_pool=preset_pool,
            )
            room_id = int(room.id)
            pending_title = (
                (room.state_json or {}).get("title_status") == "pending"
            )
        # 异步命名必须在事务提交后执行，避免线程读不到刚创建的房间。
        if pending_title:
            TitleAgentService.schedule(room_id)
        return room_id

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
            story_source = self._room_story_source(room)
            room_pool = self._room_preset_pool(room, pack)
            # GM 模式：PR 加入时先不自动装备预制卡，等玩家自己选角/车卡。
            if not room.dm_mode:
                effective_character_spec = character_spec
                if effective_character_spec is None:
                    if story_source == "generated":
                        # 生成式故事没有预设角色池：默认加号待确认占位角色。
                        sheet, character_id = pending_placeholder_sheet(), None
                    else:
                        used_names = self._used_character_names(session, room.id)
                        entry = next(
                            (
                                item
                                for item in room_pool
                                if str(item.get("name") or "") not in used_names
                            ),
                            None,
                        )
                        if entry is None:
                            sheet, character_id = pending_placeholder_sheet(), None
                        else:
                            effective_character_spec = {
                                "source": "pregen",
                                "id": str(entry.get("id") or ""),
                            }
                if effective_character_spec is not None:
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
                        preset_pool=room_pool,
                        story_source=story_source,
                    )
                story_injection = self.default_story_injection(
                    session,
                    character_id=character_id,
                    character_spec=effective_character_spec,
                    dm_mode=room.dm_mode,
                    play_mode=room_play_mode(room),
                    kp_story_injection=(
                        (room.state_json or {}).get("kp_story_injection")
                        if room.dm_mode
                        else None
                    ),
                    is_preset_story=story_source == "preset",
                    is_preset_character=self._sheet_is_pool_character(
                        sheet, room_pool
                    ),
                )
                if not is_pending_character_sheet(sheet):
                    report = ruleset.validate_character(sheet, pack=pack)
                    if not report.ok:
                        raise GameError(
                            "CHARACTER_SCHEMA_INVALID",
                            "; ".join(issue.message for issue in report.issues),
                            422,
                        )
                    sheet = report.normalized or sheet
                    sheet_name = str(sheet.get("name") or "").strip()
                    if self._room_character_name_taken(
                        session,
                        room,
                        sheet_name,
                        exclude_profile_id=profile.id,
                    ):
                        raise GameError(
                            "CHARACTER_DUPLICATED",
                            "该角色名已在房间中被使用，请更换角色",
                            409,
                        )
                    self._assign_unique_room_theme_color(session, room, sheet)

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
                            "name": (
                                PENDING_CHARACTER_LABEL
                                if is_pending_character_sheet(sheet)
                                else str(sheet.get("name", "玩家"))
                            ),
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
        room_pool_ids = preset_pool_ids(self._room_preset_pool(room, pack))
        for row, sheet in characters:
            pregen_id = str(sheet.get("_pregen_id") or "")
            if pregen_id not in room_pool_ids:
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
            if ready and member.role != "gm":
                room_character = session.scalar(
                    select(RoomCharacter).where(
                        RoomCharacter.room_id == room.id,
                        RoomCharacter.member_id == member.id,
                    )
                )
                if is_character_incomplete(room_character):
                    raise GameError(
                        "CHARACTER_INCOMPLETE",
                        "角色尚未完善，请先完善角色后再准备",
                        409,
                    )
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
        preset_pool: list[dict[str, Any]],
        character: dict[str, Any] | None,
        used_names: set[str] | None = None,
        allow_duplicate: bool = False,
        allow_placeholder: bool = False,
    ) -> tuple[dict[str, Any], bool]:
        """解析 AI 玩家要扮演的预设角色；返回 (角色卡, 是否显式指定)。

        预设角色池只在预设故事中可用；生成式故事默认返回加号待确认占位角色。
        """
        spec = dict(character or {})
        source = str(spec.get("source") or "pregen")
        story_source = self._room_story_source(room)
        if story_source != "preset":
            if source == "pregen" and str(spec.get("id") or "").strip():
                raise GameError(
                    "PRESET_POOL_STORY_ONLY",
                    "预设角色池仅在预设故事中可用；生成式故事不能选择预设角色",
                    422,
                )
            if source != "pregen":
                raise GameError(
                    "CHARACTER_SOURCE_INVALID",
                    "AI 玩家不能使用该角色来源",
                    422,
                )
            return pending_placeholder_sheet(), False
        if source != "pregen":
            raise GameError(
                "CHARACTER_SOURCE_INVALID",
                "AI 玩家只能使用当前故事提供的预设角色",
                422,
            )
        used = {str(item) for item in (used_names or set())}
        pool_by_id = {
            str(item.get("id") or ""): item
            for item in preset_pool
            if isinstance(item, dict) and str(item.get("id") or "")
        }
        pregen_id = str(spec.get("id") or "").strip()
        explicit = bool(pregen_id)
        if not pregen_id:
            pregen_id = next(
                (
                    key
                    for key, item in pool_by_id.items()
                    if str(item.get("name") or "") not in used
                ),
                "",
            )
            if not pregen_id and allow_duplicate and pool_by_id:
                pregen_id = next(iter(pool_by_id))
            if not pregen_id:
                if allow_placeholder:
                    return pending_placeholder_sheet(), False
                raise GameError(
                    "CHARACTER_ALREADY_TAKEN",
                    "当前故事没有可用的预设角色；请先移除或更换已有角色",
                    409,
                )
        entry = pool_by_id.get(pregen_id)
        if entry is None:
            raise GameError(
                "CHARACTER_NOT_FOUND", "这张预制卡不属于当前故事", 404
            )
        name = str(entry.get("name") or "")
        if name and name in used and not allow_duplicate:
            raise GameError(
                "CHARACTER_ALREADY_TAKEN",
                f"「{name}」已经在队伍里，预设角色不能重复",
                409,
            )
        sheet = copy.deepcopy(entry.get("sheet") or {})
        sheet["_pregen_id"] = pregen_id
        ensure_theme_color(sheet)
        return sheet, explicit

    def add_ai_member(
        self,
        room_id: int,
        profile_id: int,
        name: str | None = None,
        character: dict[str, Any] | None = None,
    ) -> int:
        """房主在准备环节添加一个 AI 玩家座位。

        生成式故事：AI 角色直接交给角色 Agent 完整创建，房主不能指定/调整其内容。
        预设故事：仍从本房间预设角色池分配；池中无可用角色才保留占位。
        """
        generated = False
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
            generated = self._room_story_source(room) != "preset"
            if generated and character is not None:
                source = str((character or {}).get("source") or "pregen")
                if source == "pregen" and str(
                    (character or {}).get("id") or ""
                ).strip():
                    raise GameError(
                        "PRESET_POOL_STORY_ONLY",
                        "预设角色池仅在预设故事中可用；生成式故事不能选择预设角色",
                        422,
                    )
                raise GameError(
                    "AI_CHARACTER_MANAGED",
                    "AI 玩家角色由角色 Agent 自动创建，房主不能指定或调整",
                    403,
                )

        generated_sheet: dict[str, Any] | None = None
        if generated:
            from app.application.character_agent_service import CharacterAgentService

            result = CharacterAgentService().create_ai_character_for_room(
                room_id, profile_id
            )
            generated_sheet = dict(result.get("sheet") or {})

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
            player_count = sum(1 for item in members if item.role != "gm")
            if player_count >= room.max_players:
                raise GameError("ROOM_FULL", "房间人数已满", 409)

            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            seat_no = max((member.seat_no for member in members), default=0) + 1
            if generated:
                sheet = self._normalize_generated_ai_sheet(
                    ruleset, pack, generated_sheet, room_id=room.id
                )
                self._assert_ai_name_unique(session, room, sheet)
                pending_character = False
                token_name = str(sheet.get("name") or f"AI 同伴 {seat_no}")
            else:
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
                room_pool = self._room_preset_pool(room, pack)
                sheet, _explicit_pregen = self._ai_pregen_sheet(
                    room,
                    room_pool,
                    character,
                    used_names=used_names,
                    allow_duplicate=bool(name),
                    allow_placeholder=True,
                )
                if name:
                    sheet["name"] = name
                pending_character = is_pending_character_sheet(sheet)
                token_name = str(
                    sheet.get("name")
                    or (PENDING_CHARACTER_LABEL if pending_character else "AI 同伴")
                )

            if not is_pending_character_sheet(sheet):
                self._assign_unique_room_theme_color(session, room, sheet)
            # AI-KP 模式由主持人 Agent 直接托管 AI 玩家，创建即已批准且已准备；
            # 人类 KP + AI 辅助模式必须由人类 KP 审核 AI 角色卡后才能准备。
            ai_needs_kp_approval = bool(room.dm_mode)
            member = RoomMember(
                room_id=room.id,
                user_id=None,
                profile_id=None,
                role="player",
                is_ai=True,
                seat_no=seat_no,
                ready=not ai_needs_kp_approval,
                status="joined",
            )
            session.add(member)
            session.flush()
            ai_injection = resolve_story_injection(
                play_mode=room_play_mode(room),
                dm_mode=bool(room.dm_mode),
                kp_story_injection=(
                    (room.state_json or {}).get("kp_story_injection")
                    if room.dm_mode
                    else None
                ),
                is_preset_story=self._room_story_source(room) == "preset",
                is_preset_character=self._sheet_is_pool_character(
                    sheet, self._room_preset_pool(room, pack)
                ),
            )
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
                    story_injection=ai_injection,
                    snapshot_locked_at=utcnow(),
                    approval_status=(
                        "pending" if ai_needs_kp_approval else "approved"
                    ),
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
                        "name": token_name,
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
                    "name": token_name,
                    "pending_character": pending_character,
                    "agent_generated": bool(generated),
                },
            )
            # 加入 AI 座位即开启该房间的自主轮转；旧房间不会默认被 worker 扫到。
            state = dict(room.state_json or {})
            state["ai_autoplay"] = True
            self.repo.update_state(session, room, state)
            return member.id

    def _normalize_generated_ai_sheet(
        self,
        ruleset: RuleSet,
        pack: ContentPack,
        raw_sheet: dict[str, Any] | None,
        *,
        room_id: int,
    ) -> dict[str, Any]:
        sheet = copy.deepcopy(raw_sheet or {})
        if is_pending_character_sheet(sheet):
            raise GameError(
                "AI_CHARACTER_CREATE_FAILED",
                "角色 Agent 没有返回完整的 AI 角色卡，请重试",
                502,
            )
        report = ruleset.validate_character(sheet, pack=pack)
        if not report.ok:
            raise GameError(
                "CHARACTER_SCHEMA_INVALID",
                "; ".join(issue.message for issue in report.issues),
                422,
            )
        sheet = report.normalized or sheet
        sheet["_ai_agent_generated"] = True
        ensure_theme_color(sheet)
        return sheet

    @staticmethod
    def _assert_ai_name_unique(
        session: Session, room: Room, sheet: dict[str, Any]
    ) -> None:
        name = str(sheet.get("name") or "").strip().casefold()
        if not name:
            return
        rows = session.scalars(
            select(RoomCharacter).where(RoomCharacter.room_id == room.id)
        ).all()
        for row in rows:
            existing = str(
                ((row.state_json or row.snapshot_json or {}).get("name") or "")
            ).strip().casefold()
            if existing and existing == name:
                raise GameError(
                    "CHARACTER_DUPLICATED",
                    "角色 Agent 生成的角色与房间内已有角色重复，请点击重新生成",
                    409,
                )
        sessions = (
            (room.state_json or {}).get("character_agent_sessions")
            if isinstance(room.state_json, dict)
            else {}
        )
        if isinstance(sessions, dict):
            for entry in sessions.values():
                if not isinstance(entry, dict):
                    continue
                agent_sheet = entry.get("agent_sheet")
                if not isinstance(agent_sheet, dict):
                    continue
                existing = str(agent_sheet.get("name") or "").strip().casefold()
                if existing and existing == name:
                    raise GameError(
                        "CHARACTER_DUPLICATED",
                        "角色 Agent 生成的角色与房间内已有角色重复，请点击重新生成",
                        409,
                    )

    def _ai_preset_character_locked(
        self, room: Room, room_character: RoomCharacter
    ) -> bool:
        """AI 正在扮演本房间预设角色池中的角色时锁定，不允许重新生成。"""
        if self._room_story_source(room) != "preset":
            return False
        sheet = dict(
            room_character.state_json or room_character.snapshot_json or {}
        )
        if not str(sheet.get("_pregen_id") or "").strip():
            return False
        return True

    def regenerate_ai_member_character(
        self, room_id: int, profile_id: int, member_id: int
    ) -> None:
        """房主在对应 AI 角色上选择重新生成当前 AI 角色。"""
        generated = False
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.host_profile_id != profile_id:
                raise GameError("NOT_HOST", "只有房主可以重新生成 AI 玩家角色", 403)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能重新生成 AI 角色",
                    409,
                )
            member = session.get(RoomMember, member_id)
            if member is None or member.room_id != room.id or not member.is_ai:
                raise GameError("MEMBER_NOT_FOUND", "找不到该 AI 玩家", 404)
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                raise GameError("ROOM_STATE_INVALID", "AI 玩家缺少角色卡", 409)
            if self._ai_preset_character_locked(room, room_character):
                raise GameError(
                    "AI_PRESET_CHARACTER_LOCKED",
                    "AI 玩家扮演的预设角色不允许重新生成",
                    409,
                )
            generated = self._room_story_source(room) != "preset"

        generated_sheet: dict[str, Any] | None = None
        if generated:
            from app.application.character_agent_service import CharacterAgentService

            result = CharacterAgentService().create_ai_character_for_room(
                room_id, profile_id
            )
            generated_sheet = dict(result.get("sheet") or {})

        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.host_profile_id != profile_id:
                raise GameError("NOT_HOST", "只有房主可以重新生成 AI 玩家角色", 403)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能重新生成 AI 角色",
                    409,
                )
            member = session.get(RoomMember, member_id)
            if member is None or member.room_id != room.id or not member.is_ai:
                raise GameError("MEMBER_NOT_FOUND", "找不到该 AI 玩家", 404)
            room_character = session.scalar(
                select(RoomCharacter).where(
                    RoomCharacter.room_id == room.id,
                    RoomCharacter.member_id == member.id,
                )
            )
            if room_character is None:
                raise GameError("ROOM_STATE_INVALID", "AI 玩家缺少角色卡", 409)
            if self._ai_preset_character_locked(room, room_character):
                raise GameError(
                    "AI_PRESET_CHARACTER_LOCKED",
                    "AI 玩家扮演的预设角色不允许重新生成",
                    409,
                )
            version = room.ruleset_version or "0.1.0"
            ruleset = self.ruleset_registry.resolve(room.ruleset_id, version)
            pack = self.content_loader.get(
                room.content_pack_id, room.content_pack_version
            )
            room_pool = self._room_preset_pool(room, pack)
            if generated:
                sheet = self._normalize_generated_ai_sheet(
                    ruleset, pack, generated_sheet, room_id=room.id
                )
                # 排除当前 AI 自己后检查重名。
                other_names = {
                    str((item.state_json or {}).get("name") or "").strip().casefold()
                    for item in session.scalars(
                        select(RoomCharacter).where(
                            RoomCharacter.room_id == room.id,
                            RoomCharacter.member_id != member.id,
                        )
                    ).all()
                }
                other_names.discard("")
                if str(sheet.get("name") or "").strip().casefold() in other_names:
                    raise GameError(
                        "CHARACTER_DUPLICATED",
                        "角色 Agent 生成的角色与房间内已有角色重复，请点击重新生成",
                        409,
                    )
                token_name = str(
                    sheet.get("name") or f"AI 同伴 {member.seat_no}"
                )
            else:
                used_names = self._used_character_names(
                    session, room.id, exclude_member_id=member.id
                )
                current_id = str(
                    (room_character.state_json or {}).get("_pregen_id") or ""
                )
                candidates = [
                    item
                    for item in room_pool
                    if str(item.get("name") or "") not in used_names
                ]
                other_than_current = [
                    item
                    for item in candidates
                    if str(item.get("id") or "") != current_id
                ]
                ordered = other_than_current or candidates
                if not ordered:
                    raise GameError(
                        "CHARACTER_ALREADY_TAKEN",
                        "当前故事没有其他可用的预设角色",
                        409,
                    )
                entry = ordered[0]
                sheet = copy.deepcopy(entry.get("sheet") or {})
                sheet["_pregen_id"] = str(entry.get("id") or "")
                token_name = str(entry.get("name") or sheet.get("name") or "AI 同伴")
            if not is_pending_character_sheet(sheet):
                self._assign_unique_room_theme_color(
                    session, room, sheet, exclude_member_id=member.id
                )
            room_character.snapshot_json = copy.deepcopy(sheet)
            room_character.state_json = copy.deepcopy(sheet)
            room_character.story_injection = resolve_story_injection(
                play_mode=room_play_mode(room),
                dm_mode=bool(room.dm_mode),
                kp_story_injection=(
                    (room.state_json or {}).get("kp_story_injection")
                    if room.dm_mode
                    else None
                ),
                is_preset_story=self._room_story_source(room) == "preset",
                is_preset_character=self._sheet_is_pool_character(sheet, room_pool),
            )
            room_character.snapshot_locked_at = utcnow()
            if room.dm_mode:
                # 人类 KP 模式下重新生成的角色视为新提交，需重新审批。
                room_character.approval_status = "pending"
                member.ready = False
            else:
                room_character.approval_status = "approved"
            scene = session.scalar(
                select(Scene).where(Scene.room_id == room.id).order_by(Scene.id)
            )
            if scene is not None:
                scene_json = dict(scene.scene_json)
                tokens = list(scene_json.get("tokens", []))
                for token in tokens:
                    if token.get("id") == f"player_{member.id}":
                        token["name"] = token_name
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
                    "name": token_name,
                    "regenerated": True,
                },
            )

    def update_ai_member_character(
        self,
        room_id: int,
        profile_id: int,
        member_id: int,
        character: dict[str, Any],
    ) -> None:
        """AI 玩家角色由角色 Agent 创建，房主不能手动指定/调整其中内容。"""
        del room_id, profile_id, member_id, character
        raise GameError(
            "AI_CHARACTER_MANAGED",
            "AI 玩家角色由角色 Agent 自动创建，房主不能手动调整；如需更换请使用“重新生成”",
            403,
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
            story_source = self._room_story_source(room)
            room_pool = self._room_preset_pool(room, pack)
            effective_character_spec = character_spec
            if effective_character_spec is None:
                if story_source == "generated":
                    sheet, character_id = pending_placeholder_sheet(), None
                else:
                    used_names = self._used_character_names(
                        session, room.id, exclude_member_id=member.id
                    )
                    entry = next(
                        (
                            item
                            for item in room_pool
                            if str(item.get("name") or "") not in used_names
                        ),
                        None,
                    )
                    if entry is None:
                        sheet, character_id = pending_placeholder_sheet(), None
                    else:
                        effective_character_spec = {
                            "source": "pregen",
                            "id": str(entry.get("id") or ""),
                        }
            if effective_character_spec is not None:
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
                    preset_pool=room_pool,
                    story_source=story_source,
                )
            story_injection = self.default_story_injection(
                session,
                character_id=character_id,
                character_spec=effective_character_spec,
                dm_mode=room.dm_mode,
                play_mode=room_play_mode(room),
                kp_story_injection=(
                    (room.state_json or {}).get("kp_story_injection")
                    if room.dm_mode
                    else None
                ),
                is_preset_story=story_source == "preset",
                is_preset_character=self._sheet_is_pool_character(
                    sheet, room_pool
                ),
            )
            if not is_pending_character_sheet(sheet):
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
                    used_names = self._used_character_names(
                        session, room.id, exclude_member_id=member.id
                    )
                    if pregen_name in used_names:
                        raise GameError(
                            "CHARACTER_ALREADY_TAKEN",
                            f"「{pregen_name}」已经在队伍里，预设角色不能重复",
                            409,
                        )
            if not is_pending_character_sheet(sheet):
                sheet_name = str(sheet.get("name") or "").strip()
                if not sheet.get("_pregen_id") and self._room_character_name_taken(
                    session,
                    room,
                    sheet_name,
                    exclude_member_id=member.id,
                    exclude_profile_id=profile.id,
                ):
                    raise GameError(
                        "CHARACTER_DUPLICATED",
                        "该角色名已在房间中被使用，请更换角色",
                        409,
                    )
                self._assign_unique_room_theme_color(
                    session, room, sheet, exclude_member_id=member.id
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
                        token["name"] = (
                            PENDING_CHARACTER_LABEL
                            if is_pending_character_sheet(sheet)
                            else str(sheet.get("name", "玩家"))
                        )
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
        preset_pool: list[dict[str, Any]] | None = None,
        story_source: str = "preset",
        used_names: set[str] | None = None,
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
            if story_source != "preset":
                raise GameError(
                    "PRESET_POOL_STORY_ONLY",
                    "预设角色池仅在预设故事中可用，生成式故事请选择或创建其他角色",
                    422,
                )
            pool = (
                preset_pool
                if preset_pool is not None
                else build_preset_pool(pack, module_id, story_source)
            )
            pool_by_id = {
                str(item.get("id") or ""): item
                for item in pool
                if isinstance(item, dict) and str(item.get("id") or "")
            }
            pregen_id = str(spec.get("id") or "").strip()
            if not pregen_id:
                taken = set(used_names or set())
                pregen_id = next(
                    (
                        key
                        for key, item in pool_by_id.items()
                        if str(item.get("name") or "") not in taken
                    ),
                    "",
                )
                if not pregen_id:
                    return pending_placeholder_sheet(), None
            entry = pool_by_id.get(pregen_id)
            if entry is None:
                raise GameError(
                    "CHARACTER_NOT_FOUND",
                    "这张预制卡不属于当前故事",
                    404,
                )
            sheet = copy.deepcopy(entry.get("sheet") or {})
            sheet["_pregen_id"] = str(pregen_id)
            ensure_theme_color(sheet)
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
            library_sheet = copy.deepcopy(character.sheet_json)
            ensure_theme_color(library_sheet)
            return library_sheet, character.id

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
            ensure_theme_color(sheet)
            character.sheet_json = copy.deepcopy(sheet)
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
        preset_pool: list[dict[str, Any]] | None = None,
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
        requested_title = str(spec.title or "").strip()
        auto_title_pending = bool(
            story_source == "generated"
            and not requested_title
            and settings.title_agent_llm_enabled
            and settings.llm_provider != "mock"
            and settings.deepseek_api_key
        )
        if requested_title:
            title = requested_title
            title_source = "user"
            title_status = "fixed"
            # 用户标题是唯一真源，与故事稿和准备阶段说明保持一致。
            story_data["title"] = requested_title
        elif story_source == "preset":
            title = module.title
            title_source = "preset"
            title_status = "fixed"
        elif auto_title_pending:
            # 故事 Agent 不再起标题：先用占位标题进入，由独立命名 Agent 后台生成，
            # 完成后同步更新房间标题与准备阶段说明消息。
            title = TITLE_PLACEHOLDER
            title_source = "title_agent"
            title_status = "pending"
        else:
            title = TITLE_PLACEHOLDER
            title_source = "placeholder"
            title_status = "fixed"
        title_fallback = module.title
        state = ruleset.initial_state(story_data)
        # 世界时钟必须有明确初始值，避免后台 tick 前/覆盖后变成 null。
        state.setdefault("world_clock_min", 0)
        state["story_instance_id"] = story_data["instance"]["id"]
        # tags 保留给大厅匹配/筛选；story_tags 才进入预设或生成故事的上下文。
        state["tags"] = list(spec.tags)
        state["story_tags"] = [] if story_source == "preset" else list(spec.tags)
        state["story_source"] = story_source
        # 每个房间独立保存自己的预设角色池快照；生成式故事永远为空池。
        state["preset_character_pool"] = copy.deepcopy(preset_pool or [])
        state["title_source"] = title_source
        state["title_status"] = title_status
        state["title_fallback"] = title_fallback
        # 玩家冒险设想进入 GM 上下文；标签只作参考，文字优先级更高。
        # 统一截断口径见 app/domain/story_inputs.py：房间保存 1000 字。
        state["adventure_prompt"] = clip_adventure(
            spec.adventure, limit=ADVENTURE_STORAGE_MAX_CHARS
        )
        state["story_stage"] = "draft" if story_source == "generated" else "final"
        if spec.story_pipeline_llm is not None:
            state["story_pipeline_llm"] = bool(spec.story_pipeline_llm)
        state["gm_mode"] = bool(spec.dm_mode)
        state["play_mode"] = (
            "roleplay"
            if story_source == "preset"
            else normalize_play_mode(spec.play_mode)
        )
        # 人类 KP 显式注入策略（空 = 按玩法模式默认）；筹备候选角色列表。
        state["kp_story_injection"] = ""
        state["prep_characters"] = []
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
        # 进入准备阶段后由故事主持/故事 Agent 在聊天区输出当前故事梗概；
        # 人类 KP 的生成式故事在发布时再输出（可能带 brief 修改后的梗概）。
        post_synopsis = (not spec.dm_mode) or story_source == "preset"
        synopsis_text = (
            prep_synopsis_text(story_data, state, fallback_title=title_fallback)
            if post_synopsis
            else ""
        )
        if synopsis_text:
            state["prep_synopsis_sent"] = True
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
            ready=False,
            status="joined",
        )
        session.add(member)
        session.flush()

        # GM 模式房主是 GM，不占玩家角色位；角色由 PR 自行选择/创建。
        if not spec.dm_mode:
            if not is_pending_character_sheet(sheet):
                self._assign_unique_room_theme_color(session, room, sheet)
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
        if synopsis_text:
            master_label = master_label_for_ruleset(spec.ruleset_id)
            author_name = (
                f"{master_label}（故事主持）"
                if spec.dm_mode
                else f"{master_label}（AI）"
            )
            self.repo.append_event(
                session,
                room,
                "room.chat",
                "table",
                "table",
                "system" if spec.dm_mode else "ai",
                None,
                {
                    "text": synopsis_text,
                    "author_name": author_name,
                    "ai": False,
                    "from": "host_agent",
                    "phase": "prep_synopsis",
                },
            )
        return room

    def _room_code(self, session: Session) -> str:
        code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        while session.scalar(select(Room).where(Room.code == code)):
            code = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(6))
        return code
