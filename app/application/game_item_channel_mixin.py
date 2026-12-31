"""GameService 切片：道具、A2A 反馈与 GM 私聊频道。

从 game_service.py 抽离的道具列表/使用/分享/丢弃、A2A 反馈和 GM 私聊频道方法，
通过 Mixin 复用原服务依赖与事务边界。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.application.a2a_feedback_service import A2AFeedbackService
from app.config import settings
from app.domain.errors import GameError
from app.domain.item_visibility import public_item_visible
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.views import SessionView
from app.infrastructure.db.models import RoomMember
from app.infrastructure.db.session import db_session
from app.domain.rulesets.spi import active_sheet_for as active_sheet


class GameItemChannelMixin:
    def list_items(
        self, session_id: int, profile_id: int, *, all_players: bool = False
    ) -> list[dict[str, Any]]:
        """玩家视角背包；房主可用 all_players 查看全队。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            state = dict(room.state_json or {})
            if all_players:
                self._require_host(room, profile_id)
                items = self.repo.list_items(
                    session,
                    room.id,
                    profile_id=None,
                    include_public=False,
                )
                names: dict[int, str] = {}
                member_names: dict[int, str] = {}
                for room_member in self.repo.list_members(session, room.id):
                    if room_member.profile_id is not None:
                        profile = self.repo.get_profile(
                            session, room_member.profile_id
                        )
                        names[room_member.profile_id] = (
                            profile.display_name if profile else ""
                        )
                    if room_member.is_ai:
                        room_character = self.repo.get_room_character_for_member(
                            session, room.id, room_member.id
                        )
                        sheet = active_sheet(room_character) if room_character else {}
                        member_names[room_member.id] = str(
                            sheet.get("name") or "AI 同伴"
                        )
                result: list[dict[str, Any]] = []
                for item in items:
                    data = self.repo.item_to_dict(item)
                    if item.owner_profile_id:
                        data["owner_name"] = names.get(item.owner_profile_id, "")
                    elif getattr(item, "owner_member_id", None):
                        data["owner_name"] = member_names.get(
                            item.owner_member_id, ""
                        )
                    else:
                        data["owner_name"] = ""
                    result.append(data)
                return result
            items = self.repo.list_items(
                session,
                room.id,
                profile_id=profile_id,
                include_public=True,
            )
            return [
                self.repo.item_to_dict(item)
                for item in items
                if item.container != "public"
                or public_item_visible(state, item.node_id, profile_id, item.clue_id)
            ]

    def items_payload(
        self,
        session_id: int,
        profile_id: int,
        *,
        all_players: bool = False,
    ) -> dict[str, Any]:
        """背包列表 + 容量；个人有上限，公共无上限。"""
        items = self.list_items(session_id, profile_id, all_players=all_players)
        with db_session() as session:
            room = self._require_room(session, session_id)
            used = len(
                self.repo.list_items(
                    session,
                    room.id,
                    profile_id=profile_id,
                    include_public=False,
                    container="personal",
                    status="active",
                )
            )
        return {
            "items": items,
            "capacity": {
                "personal_limit": settings.item_personal_capacity,
                "personal_used": used,
                "public_limit": None,
            },
        }

    def use_item(
        self, session_id: int, profile_id: int, item_id: int
    ) -> dict[str, Any]:
        """玩家使用道具：校验归属/次数，应用效果并扣次数。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if member.role == "gm":
                raise GameError("GM_CANNOT_ACT", f"{master_label_for_ruleset(room.ruleset_id)}不能使用玩家道具", 403)
            room_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            ctx = self._tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                room_character=room_character,
            )
            result = self.tools.execute(ctx, "use_item", {"item_id": item_id})
            if not result.get("ok"):
                raise GameError(
                    "ITEM_USE_FAILED",
                    str(result.get("error") or "道具使用失败"),
                    422,
                )
            return result["result"]

    def share_item(
        self, session_id: int, profile_id: int, item_id: int
    ) -> dict[str, Any]:
        """玩家公开个人道具：同一件道具从个人标签改为公共标签。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            if room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            if member.role == "gm":
                raise GameError("GM_CANNOT_ACT", f"{master_label_for_ruleset(room.ruleset_id)}不能公开玩家道具", 403)
            room_character = self._member_character(session, room, member)
            ruleset, pack = self._resolve_room_ruleset(session, room)
            ctx = self._tool_context(
                session,
                room,
                member,
                ruleset,
                pack,
                room_character=room_character,
            )
            result = self.tools.execute(ctx, "share_item", {"item_id": item_id})
            if not result.get("ok"):
                raise GameError(
                    "ITEM_SHARE_FAILED",
                    str(result.get("error") or "道具公开失败"),
                    422,
                )
            return result["result"]

    def discard_item(
        self, session_id: int, profile_id: int, item_id: int
    ) -> dict[str, Any]:
        """丢弃个人道具；不可撤销，只允许本人操作。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            item = self.repo.get_item(session, room.id, item_id)
            if item is None or item.status != "active":
                raise GameError("ITEM_NOT_FOUND", "道具不存在或已失效", 404)
            if item.container != "personal":
                raise GameError(
                    "ITEM_NOT_DISCARDABLE", "公共背包道具不能由玩家丢弃", 403
                )
            if item.owner_profile_id != profile_id:
                raise GameError("ITEM_NOT_OWNED", "这不是你的道具", 403)
            item = self.repo.update_item(session, item, status="discarded")
            item_dict = self.repo.item_to_dict(item)
            self.repo.append_event(
                session,
                room,
                "item.discarded",
                "table",
                f"player:{profile_id}",
                "player",
                None,
                {"item": item_dict},
                canon=True,
            )
            return item_dict

    def record_a2a_feedback(
        self, session_id: int, profile_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """记录 A2A 反馈；只写事件，不直接改游戏状态。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            self._require_host(room, profile_id)
            return A2AFeedbackService(self.repo).record(session, room, payload)

    def send_gm_message(
        self,
        session_id: int,
        sender_profile_id: int,
        target_profile_id: int,
        text: str,
    ) -> SessionView:
        """真人 GM 向指定玩家的 GM 密语频道发送消息。"""
        text = text.strip()
        if not text:
            raise GameError("EMPTY_GM_MESSAGE", "密语不能为空", 422)
        with db_session() as session:
            room = self._require_room(session, session_id)
            if not room.dm_mode:
                raise GameError(
                    "GM_CHANNEL_DISABLED",
                    f"这个房间由 AI {master_label_for_ruleset(room.ruleset_id)} 主持，真人 {master_label_for_ruleset(room.ruleset_id)} 频道未启用",
                    403,
                )
            self._require_host(room, sender_profile_id)
            target = session.scalar(
                select(RoomMember).where(
                    RoomMember.room_id == room.id,
                    RoomMember.profile_id == target_profile_id,
                )
            )
            if target is None or target.profile_id is None:
                raise GameError("MEMBER_NOT_FOUND", "目标玩家不在房间", 404)
            self.repo.append_event(
                session,
                room,
                "gm.message",
                f"gm:{target.profile_id}",
                f"player:{target.profile_id}",
                "human",
                None,
                {
                    "text": text,
                    "from": "human_gm",
                    "target_profile_id": target.profile_id,
                },
                canon=True,
            )
            return self._build_view(session, room, profile_id=sender_profile_id)

    def list_gm_channels(self, session_id: int, profile_id: int) -> list[dict]:
        with db_session() as session:
            room = self._require_room(session, session_id)
            if not room.dm_mode:
                raise GameError("GM_CHANNEL_DISABLED", f"真人 {master_label_for_ruleset(room.ruleset_id)} 频道未启用", 403)
            self._require_host(room, profile_id)
            return self.repo.list_gm_events(session, room.id)

    def share_secret(self, session_id: int, profile_id: int) -> SessionView:
        """玩家主动同意把暗线公开到全桌；AI 不能代替玩家做这个决定。"""
        with db_session() as session:
            room = self._require_room(session, session_id)
            member = self._select_member(session, room, profile_id)
            room_character = self._member_character(session, room, member)
            if room_character is None:
                raise GameError("ROOM_CHARACTER_MISSING", "没有角色卡", 409)
            sheet = active_sheet(room_character)
            secret = str(sheet.get("secret_line") or "").strip()
            if not secret:
                raise GameError("SECRET_LINE_EMPTY", "当前角色没有暗线", 409)
            profile = (
                self.repo.get_profile(session, member.profile_id)
                if member.profile_id
                else None
            )
            self.repo.append_event(
                session,
                room,
                "secret.shared",
                "table",
                "table",
                "player",
                member.id,
                {
                    "text": f"（公开暗线）{secret}",
                    "author_name": profile.display_name if profile else "玩家",
                    "profile_id": member.profile_id,
                },
                canon=True,
            )
            return self._build_view(session, room, profile_id=profile_id)

