"""筹备阶段候选角色服务：按需调用角色 Agent 生成候选（故事 + 暗线）。

只允许房主（人类 KP）在准备阶段按需触发，不自动预生成整批角色；
候选角色完整卡保存在房主可见的服务端房间状态中，前端视图按可见性投影。
"""

from __future__ import annotations

import copy
import secrets
from typing import Any

from sqlalchemy import select

from app.application.character_agent_service import CharacterAgentService
from app.application.story_prep_service import StoryPrepService
from app.config import settings
from app.domain.errors import GameError
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.play_mode import (
    play_mode_label,
    room_play_mode,
    story_prep_guidance,
)
from app.domain.prep_character import (
    all_players_ready,
    visible_prep_characters,
)
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.models import Room, RoomMember
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session
from app.rulesets.factory import default_registry


def _background_text(sheet: dict[str, Any]) -> str:
    background = sheet.get("background")
    if isinstance(background, dict):
        return str(
            background.get("personal_description")
            or background.get("ideology")
            or ""
        ).strip()
    if isinstance(background, str):
        return background.strip()
    return str(sheet.get("story") or "").strip()


class PrepCharacterService:
    def __init__(self, repo: GameRepository | None = None) -> None:
        self.repo = repo or GameRepository()

    def _require_kp_host(self, room: Room, profile_id: int) -> None:
        if room.host_profile_id != profile_id:
            raise GameError(
                "NOT_HOST",
                f"只有房主 {master_label_for_ruleset(room.ruleset_id)} 可以生成候选角色",
                403,
            )
        if not room.dm_mode:
            raise GameError(
                "NOT_GM_ROOM",
                f"只有人类 {master_label_for_ruleset(room.ruleset_id)} 房间可以生成候选角色",
                409,
            )

    def generate(
        self,
        room_id: int,
        profile_id: int,
        *,
        prompt: str = "",
    ) -> dict[str, Any]:
        """调用角色 Agent 生成一名候选角色并保存到房间筹备区。"""
        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能生成筹备角色",
                    409,
                )
            self._require_kp_host(room, profile_id)
            brief = StoryPrepService(self.repo).brief(room)
            play_mode = room_play_mode(room)
            title = str(brief.get("title") or room.title or "")
            synopsis = str(
                brief.get("synopsis")
                or (room.run_sheet_json or {}).get("premise")
                or ""
            ).strip()
            version = room.ruleset_version or "0.1.0"
            ruleset = default_registry().resolve(room.ruleset_id, version)
            pack = ContentPackLoader().get(
                room.content_pack_id, room.content_pack_version
            )
            user_message = (
                f"请为故事《{title}》生成一名可供玩家进入时参考或选用的候选角色。\n"
                f"故事梗概：{synopsis[:900]}\n"
                f"玩法模式：{play_mode_label(play_mode)}。"
                f"{story_prep_guidance(play_mode)}\n"
                "请直接给出完整角色：姓名、职业、背景故事，以及只对该角色与主持人"
                "可见的暗线 secret_line；属性与技能满足本局要求。"
            )
            extra = str(prompt or "").strip()
            if extra:
                user_message += f"\n主持人的额外要求：{extra[:800]}"
            room_id_value = room.id

        result = CharacterAgentService().chat(
            profile_id,
            [{"role": "user", "content": user_message}],
            room_id=room_id_value,
            intent="prep_character_generation",
        )
        sheet = copy.deepcopy(result.get("sheet") or {})
        if not isinstance(sheet, dict) or not sheet:
            raise GameError("PREP_CHARACTER_EMPTY", "角色 Agent 没有返回可用角色卡", 502)
        # 校验并归一化角色卡；失败时保留原始卡但不伪装通过校验。
        try:
            report = ruleset.validate_character(sheet, pack=pack)
            if report.ok:
                sheet = report.normalized or sheet
        except Exception:  # noqa: BLE001 - 校验失败不阻断候选生成，选择时仍会校验
            pass
        name = str(sheet.get("name") or "").strip() or "未命名候选角色"
        occupation = str(sheet.get("occupation") or "").strip()
        story = _background_text(sheet) or str(result.get("reply") or "").strip()
        secret_line = str(sheet.get("secret_line") or "").strip()
        trace = result.get("trace") if isinstance(result.get("trace"), dict) else {}
        source = str(trace.get("source") or "")
        if not source:
            source = "mock" if settings.llm_provider == "mock" else "model"
        from app.infrastructure.db.models import utcnow

        item = {
            "id": f"prep_{secrets.token_hex(4)}",
            "name": name,
            "occupation": occupation,
            "story": story,
            "secret_line": secret_line,
            "sheet": sheet,
            "selected_by_profile_id": None,
            "created_at": utcnow().isoformat(),
            "created_by_profile_id": profile_id,
            "source": source,
        }
        with db_session() as session:
            room = session.get(Room, room_id_value, with_for_update=True)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            state = dict(room.state_json or {})
            items = list(state.get("prep_characters") or [])
            items.append(item)
            state["prep_characters"] = items
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "story.prep.character_generated",
                "dm",
                "dm",
                "system",
                profile_id,
                {
                    "prep_character_id": item["id"],
                    "name": item["name"],
                    "source": item["source"],
                },
                canon=False,
            )
            members = self.repo.list_members(session, room.id)
            return {
                "item": visible_prep_characters(
                    [item],
                    viewer_profile_id=profile_id,
                    is_kp=True,
                    players_all_ready=all_players_ready(members),
                )[0],
                "items": visible_prep_characters(
                    state["prep_characters"],
                    viewer_profile_id=profile_id,
                    is_kp=True,
                    players_all_ready=all_players_ready(members),
                ),
            }

    def select(
        self,
        room_id: int,
        profile_id: int,
        prep_character_id: str,
    ) -> None:
        """玩家选用筹备候选角色：创建角色卡并装备到自己的座位。"""
        from app.application.character_service import CharacterService
        from app.application.room_service import RoomService

        with db_session() as session:
            room = session.get(Room, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            if room.status != "lobby":
                raise GameError(
                    "ROOM_STATE_INVALID",
                    f"房间当前状态为 {room.status}，不能选用角色",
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
            if member.role == "gm":
                raise GameError("GM_NO_CHARACTER", "主持人不需要选择玩家角色", 409)
            state = dict(room.state_json or {})
            items = list(state.get("prep_characters") or [])
            item = next(
                (
                    entry
                    for entry in items
                    if isinstance(entry, dict)
                    and str(entry.get("id") or "") == prep_character_id
                ),
                None,
            )
            if item is None:
                raise GameError("PREP_CHARACTER_NOT_FOUND", "候选角色不存在", 404)
            selected_by = item.get("selected_by_profile_id")
            if selected_by is not None and int(selected_by) != int(profile_id):
                raise GameError(
                    "PREP_CHARACTER_TAKEN",
                    "这个候选角色已经被其他玩家选用",
                    409,
                )
            sheet = copy.deepcopy(item.get("sheet") or {})
            if not sheet:
                raise GameError("PREP_CHARACTER_EMPTY", "候选角色缺少角色卡", 409)
            candidate_name = str(item.get("name") or "")
        sheet = CharacterService().validate_room_character_sheet(
            room_id, profile_id, sheet
        )
        RoomService().set_room_character(
            room_id,
            profile_id,
            {"source": "inline", "sheet": sheet},
        )
        with db_session() as session:
            room = session.get(Room, room_id, with_for_update=True)
            if room is None:
                return
            state = dict(room.state_json or {})
            updated_items = []
            for entry in state.get("prep_characters") or []:
                if not isinstance(entry, dict):
                    continue
                entry = dict(entry)
                if str(entry.get("id") or "") == prep_character_id:
                    entry["selected_by_profile_id"] = profile_id
                elif (
                    entry.get("selected_by_profile_id") is not None
                    and int(entry["selected_by_profile_id"]) == int(profile_id)
                ):
                    entry["selected_by_profile_id"] = None
                updated_items.append(entry)
            state["prep_characters"] = updated_items
            self.repo.update_state(session, room, state)
            self.repo.append_event(
                session,
                room,
                "prep_character.selected",
                "table",
                "table",
                "system",
                profile_id,
                {
                    "prep_character_id": prep_character_id,
                    "name": candidate_name,
                },
            )

    @staticmethod
    def visible_for_viewer(
        session: Any,
        repo: GameRepository,
        room: Room,
        profile_id: int | None,
    ) -> list[dict[str, Any]]:
        """按查看者投影筹备角色列表（隐藏未授权的暗线与角色卡）。"""
        state = dict(room.state_json or {})
        items = state.get("prep_characters") or []
        if not items:
            return []
        members = repo.list_members(session, room.id)
        is_kp = bool(room.dm_mode) and (
            (profile_id is not None and profile_id == room.host_profile_id)
            or any(
                member.profile_id == profile_id and member.role == "gm"
                for member in members
            )
        )
        return visible_prep_characters(
            items,
            viewer_profile_id=profile_id,
            is_kp=is_kp,
            players_all_ready=all_players_ready(members),
        )

