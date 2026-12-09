"""故事外仓库：账号级持久道具的查询、搜索与房间转移。

边界：
- 仓库不绑定角色；
- 带入：仓库 → 房间个人背包，仓库记录标记 in_room；
- 带出：房间个人背包 → 仓库，房间道具标记 transferred；
- 仓库来源的道具在房间结束/消耗时回到仓库或标记删除；
- 只返回当前账号的 active 道具。
"""

from __future__ import annotations

import copy
from typing import Any

from app.config import settings
from app.domain.errors import GameError
from app.domain.item_visibility import item_capacity
from app.infrastructure.content.loader import ContentPackLoader
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session

DEFAULT_PACK_BY_SLOT = {
    "coc": "core_coc7e",
    "dnd": "core_dnd5e_srd",
    "custom": "custom_lighthouse",
}


class WarehouseService:
    def __init__(
        self,
        repo: GameRepository | None = None,
        loader: ContentPackLoader | None = None,
    ) -> None:
        self.repo = repo or GameRepository()
        self.loader = loader or ContentPackLoader()

    def _capacity(self, profile, key: str, default: int) -> int:
        pack_id = DEFAULT_PACK_BY_SLOT.get(str(profile.slot or ""))
        if not pack_id:
            return int(default)
        try:
            pack = self.loader.get(pack_id)
        except Exception:
            return int(default)
        return item_capacity(pack, key, default)

    def _require_profile(self, session, user_id: int, profile_id: int):
        """资产按档案隔离：拒绝访问其他账号或其他档案的道具。"""
        profile = self.repo.get_profile(session, profile_id)
        if profile is None or profile.user_id != user_id:
            raise GameError("PROFILE_NOT_FOUND", "档案不存在", 404)
        return profile

    def list_items(self, profile_id: int, query: str = "") -> list[dict[str, Any]]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            self._require_profile(session, user.id, profile_id)
            items = self.repo.list_warehouse_items(
                session, user.id, profile_id, query, container="warehouse"
            )
            return [self.repo.warehouse_item_to_dict(item) for item in items]

    def list_backpack(self, profile_id: int, query: str = "") -> list[dict[str, Any]]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            self._require_profile(session, user.id, profile_id)
            items = self.repo.list_warehouse_items(
                session, user.id, profile_id, query, container="backpack"
            )
            return [self.repo.warehouse_item_to_dict(item) for item in items]

    def history(
        self,
        profile_id: int,
        limit: int = 50,
        offset: int = 0,
        action: str | None = None,
    ) -> list[dict[str, Any]]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            self._require_profile(session, user.id, profile_id)
            events = self.repo.list_warehouse_events(
                session,
                user.id,
                profile_id,
                limit,
                offset=offset,
                action=action,
            )
            return [self.repo.warehouse_event_to_dict(event) for event in events]

    def delete_item(
        self, item_id: int, container: str, profile_id: int
    ) -> dict[str, Any]:
        """删除仓库/账号背包道具；不可撤销，保留审计事件。"""
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            self._require_profile(session, user.id, profile_id)
            item = self.repo.get_warehouse_item(session, item_id, user.id, profile_id)
            if item is None or item.status != "active" or item.container != container:
                raise GameError("ACCOUNT_ITEM_NOT_FOUND", "道具不存在", 404)
            self.repo.update_warehouse_item(session, item, status="deleted")
            self.repo.append_warehouse_event(
                session,
                user.id,
                "delete",
                item_id=item.id,
                from_container=item.container,
                profile_id=profile_id,
                payload={"name": item.name},
            )
            return self.repo.warehouse_item_to_dict(item)

    def move_to_backpack(self, item_id: int, profile_id: int) -> dict[str, Any]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            profile = self._require_profile(session, user.id, profile_id)
            item = self.repo.get_warehouse_item(session, item_id, user.id, profile_id)
            if item is None or item.status != "active" or item.container != "warehouse":
                raise GameError("WAREHOUSE_ITEM_NOT_FOUND", "仓库道具不存在", 404)
            current = self.repo.list_warehouse_items(
                session, user.id, profile_id, container="backpack"
            )
            limit = self._capacity(
                profile, "account_capacity", settings.item_account_backpack_capacity
            )
            if len(current) >= limit:
                raise GameError(
                    "ACCOUNT_BACKPACK_FULL",
                    f"账号背包已满（上限 {limit}）",
                    409,
                )
            self.repo.update_warehouse_item(session, item, container="backpack")
            self.repo.append_warehouse_event(
                session,
                user.id,
                "move_to_backpack",
                item_id=item.id,
                from_container="warehouse",
                to_container="backpack",
                profile_id=profile_id,
                payload={"name": item.name},
            )
            return self.repo.warehouse_item_to_dict(item)

    def move_to_warehouse(self, item_id: int, profile_id: int) -> dict[str, Any]:
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            profile = self._require_profile(session, user.id, profile_id)
            item = self.repo.get_warehouse_item(session, item_id, user.id, profile_id)
            if item is None or item.status != "active" or item.container != "backpack":
                raise GameError("BACKPACK_ITEM_NOT_FOUND", "账号背包道具不存在", 404)
            current = self.repo.list_warehouse_items(
                session, user.id, profile_id, container="warehouse"
            )
            limit = self._capacity(
                profile, "warehouse_capacity", settings.item_warehouse_capacity
            )
            if len(current) >= limit:
                raise GameError(
                    "WAREHOUSE_FULL",
                    f"仓库已满（上限 {limit}）",
                    409,
                )
            self.repo.update_warehouse_item(session, item, container="warehouse")
            self.repo.append_warehouse_event(
                session,
                user.id,
                "move_to_warehouse",
                item_id=item.id,
                from_container="backpack",
                to_container="warehouse",
                profile_id=profile_id,
                payload={"name": item.name},
            )
            return self.repo.warehouse_item_to_dict(item)

    def withdraw(
        self, warehouse_item_id: int, room_id: int, profile_id: int
    ) -> dict[str, Any]:
        """仓库道具带入当前房间的个人背包。"""
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            profile = self._require_profile(session, user.id, profile_id)
            warehouse_item = self.repo.get_warehouse_item(
                session, warehouse_item_id, user.id, profile_id
            )
            if warehouse_item is None or warehouse_item.status != "active":
                raise GameError("WAREHOUSE_ITEM_NOT_FOUND", "仓库道具不存在", 404)
            room = self.repo.get_room(session, room_id)
            if room is None or room.status != "playing":
                raise GameError("ROOM_NOT_PLAYING", "房间不在进行中", 409)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            existing = self.repo.list_items(
                session,
                room.id,
                profile_id=profile_id,
                include_public=False,
                container="personal",
                status="active",
            )
            limit = self._capacity(
                profile, "personal_capacity", settings.item_personal_capacity
            )
            if len(existing) >= limit:
                raise GameError(
                    "ITEM_BACKPACK_FULL",
                    f"个人背包已满（上限 {limit}）",
                    409,
                )
            item = self.repo.create_item(
                session,
                room,
                owner_profile_id=profile_id,
                container="personal",
                item_type="session_item",
                name=warehouse_item.name,
                description=warehouse_item.description,
                uses_remaining=warehouse_item.uses_remaining,
                effects=copy.deepcopy(warehouse_item.effects_json or []),
                visibility="personal",
                source_type="warehouse",
                source_id=str(warehouse_item.id),
            )
            self.repo.update_warehouse_item(session, warehouse_item, status="in_room")
            self.repo.append_warehouse_event(
                session,
                user.id,
                "withdraw",
                item_id=warehouse_item.id,
                from_container=warehouse_item.container,
                to_container="room",
                room_id=room.id,
                profile_id=profile_id,
                payload={"name": warehouse_item.name},
            )
            item_dict = self.repo.item_to_dict(item)
            self.repo.append_event(
                session,
                room,
                "warehouse.withdrawn",
                "table",
                f"player:{profile_id}",
                "player",
                None,
                {
                    "warehouse_item_id": warehouse_item.id,
                    "item": item_dict,
                },
                canon=True,
            )
            return {
                "item": item_dict,
                "warehouse_item": self.repo.warehouse_item_to_dict(warehouse_item),
            }

    def deposit(self, room_id: int, profile_id: int, item_id: int) -> dict[str, Any]:
        """房间个人背包 → 仓库；仓库来源道具优先原样归还。"""
        with db_session() as session:
            user = self.repo.get_or_create_demo_user(session)
            profile = self._require_profile(session, user.id, profile_id)
            room = self.repo.get_room(session, room_id)
            if room is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            member = self.repo.get_member_by_profile(session, room.id, profile_id)
            if member is None:
                raise GameError("MEMBER_NOT_FOUND", "你不在这个房间", 404)
            item = self.repo.get_item(session, room.id, item_id)
            if item is None or item.status != "active":
                raise GameError("ITEM_NOT_FOUND", "道具不存在或已失效", 404)
            if item.container != "personal" or item.owner_profile_id != profile_id:
                raise GameError("ITEM_NOT_OWNED", "这不是你的个人道具", 403)

            if item.source_type == "warehouse" and item.source_id:
                warehouse_item = self.repo.get_warehouse_item(
                    session, int(item.source_id), user.id, profile_id
                )
                if warehouse_item is not None:
                    self.repo.update_warehouse_item(
                        session,
                        warehouse_item,
                        status="active",
                        uses_remaining=item.uses_remaining,
                        effects_json=copy.deepcopy(item.effects_json or []),
                    )
                    self.repo.update_item(session, item, status="transferred")
                    self.repo.append_warehouse_event(
                        session,
                        user.id,
                        "return",
                        item_id=warehouse_item.id,
                        from_container="room",
                        to_container=warehouse_item.container,
                        room_id=room.id,
                        profile_id=profile_id,
                        payload={"name": warehouse_item.name},
                    )
                    warehouse_dict = self.repo.warehouse_item_to_dict(warehouse_item)
                    self.repo.append_event(
                        session,
                        room,
                        "warehouse.returned",
                        "table",
                        f"player:{profile_id}",
                        "player",
                        None,
                        {
                            "warehouse_item_id": warehouse_item.id,
                            "room_item_id": item.id,
                        },
                        canon=True,
                    )
                    return {
                        "warehouse_item": warehouse_dict,
                        "item": self.repo.item_to_dict(item),
                    }

            current = self.repo.list_warehouse_items(
                session, user.id, profile_id, container="backpack"
            )
            limit = self._capacity(
                profile, "account_capacity", settings.item_account_backpack_capacity
            )
            if len(current) >= limit:
                raise GameError(
                    "ACCOUNT_BACKPACK_FULL",
                    f"账号背包已满（上限 {limit}）",
                    409,
                )
            warehouse_item = self.repo.create_warehouse_item(
                session,
                user.id,
                profile_id=profile_id,
                name=item.name,
                description=item.description,
                item_type="persistent_item",
                uses_remaining=item.uses_remaining,
                effects=copy.deepcopy(item.effects_json or []),
                source="room",
                container="backpack",
            )
            self.repo.update_item(session, item, status="transferred")
            self.repo.append_warehouse_event(
                session,
                user.id,
                "deposit",
                item_id=warehouse_item.id,
                from_container="room",
                to_container="backpack",
                room_id=room.id,
                profile_id=profile_id,
                payload={"name": warehouse_item.name},
            )
            warehouse_dict = self.repo.warehouse_item_to_dict(warehouse_item)
            self.repo.append_event(
                session,
                room,
                "warehouse.deposited",
                "table",
                f"player:{profile_id}",
                "player",
                None,
                {
                    "warehouse_item_id": warehouse_item.id,
                    "room_item_id": item.id,
                    "name": item.name,
                },
                canon=True,
            )
            return {
                "warehouse_item": warehouse_dict,
                "item": self.repo.item_to_dict(item),
            }
