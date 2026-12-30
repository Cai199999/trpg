import copy
import json
import re
import secrets
import string
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.config import settings
from app.domain.errors import GameError, StaleRoomStateError
from app.domain.mode_labels import master_label_for_ruleset
from app.domain.combat import combat_summary
from app.domain.auth_context import current_user_id
from app.domain.views import (
    CharacterView,
    MapTokenView,
    MapView,
    MapZoneView,
    MessageView,
    SessionView,
)
from app.infrastructure.db.models import (
    AgentJob,
    Character,
    Event,
    Feedback,
    InteractionEvent,
    ItemInstance,
    Profile,
    Room,
    RoomCharacter,
    RoomMember,
    Scene,
    SecretThread,
    SessionArchive,
    TurnSnapshot,
    User,
    WarehouseEvent,
    WarehouseItem,
    utcnow,
)


def _as_utc(value: datetime | None) -> datetime | None:
    """统一按 UTC 处理时间。

    SQLite 读出的 DateTime 是 naive（无时区），但写入时都是 utcnow()；
    这里把 naive 视为 UTC，避免本地时区造成游玩时长偏移。
    """
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso_utc(value: datetime | None) -> str | None:
    """序列化为带 Z 的 UTC ISO 字符串，方便前端与其他客户端解析。"""
    normalized = _as_utc(value)
    if normalized is None:
        return None
    return normalized.isoformat().replace("+00:00", "Z")


DEMO_PUBLIC_ID = "DEMO0001"
DEMO_CHARACTER = {
    "name": "记者",
    "hp": 12,
    "max_hp": 12,
    "sanity": 55,
    "max_sanity": 55,
    "attributes": {"str": 12, "dex": 12, "int": 13, "con": 11, "cha": 12},
    "skills": {
        "athletics": 95,
        "investigation": 95,
        "occult": 95,
        "listen": 50,
    },
    "inventory": ["笔记本", "手电"],
    "story": "你是一名地方记者，为了追查守塔人失踪案来到岛上。",
}


def load_run_sheet() -> dict:
    path = Path(settings.content_dir) / "lighthouse_30.json"
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _room_code() -> str:
    alphabet = string.ascii_uppercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _split_noun_text(value: Any) -> list[str]:
    return [
        item.strip()
        for item in re.split(r"[；;、,，/]|——|—", str(value or ""))
        if item.strip()
    ]


def _collect_narration_nouns(
    run_sheet: dict[str, Any],
    *,
    zones: list[Any],
    tokens: list[Any],
    sheet: dict[str, Any],
    members: list[dict[str, Any]],
    items: list[Any],
    state: dict[str, Any],
) -> list[str]:
    """只收集玩家已知的专有名词，供前端叙事高亮；不暴露隐藏区域/秘密。"""
    nouns: set[str] = set()

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if not text or not (2 <= len(text) <= 24):
            return
        if text.isdigit():
            return
        nouns.add(text)

    for zone in zones:
        if getattr(zone, "visible", False):
            add(getattr(zone, "name", ""))
    for token in tokens:
        add(getattr(token, "name", ""))
    for member in members:
        add(member.get("character_name") or member.get("display_name"))
    for key in ("name", "important_person", "precious_item", "meaningful_place"):
        add(sheet.get(key))
    for part in _split_noun_text(sheet.get("key_connections")):
        add(part)
    for item in items:
        add(getattr(item, "name", ""))
    discovered = {str(item) for item in (state.get("clues") or [])}
    for clue in run_sheet.get("clues") or []:
        if not isinstance(clue, dict) or str(clue.get("id")) not in discovered:
            continue
        for match in re.findall(
            r"[「“\"]([^」”\"]{2,24})[」”\"]", str(clue.get("text") or "")
        ):
            add(match)
    return sorted(nouns, key=lambda item: (-len(item), item))[:80]


class GameRepository:
    """MVP 仓库：把 SQLAlchemy 查询收在这里，应用层不写 SQL。"""

    def get_or_create_demo_user(self, session: Session) -> User:
        # 有真实登录上下文时优先返回登录用户；否则退回 demo 用户。
        user_id = current_user_id.get()
        if user_id is not None:
            user = session.get(User, user_id)
            if user is not None:
                return user
            # 统一入口签发的共享账号：模式库只保留同 id 的轻量镜像，
            # 账号真源仍然是 portal 的 user 表。
            user = User(
                id=user_id,
                public_id=f"U{user_id:010d}"[:12],
                display_name="玩家",
                status="active",
            )
            session.add(user)
            session.flush()
            return user
        user = session.scalar(select(User).where(User.public_id == DEMO_PUBLIC_ID))
        if user:
            return user
        user = User(public_id=DEMO_PUBLIC_ID, display_name="测试玩家")
        session.add(user)
        session.flush()
        return user

    def create_demo_session(self, session: Session) -> Room:
        run_sheet = load_run_sheet()
        user = self.get_or_create_demo_user(session)
        profile = session.scalar(
            select(Profile).where(Profile.user_id == user.id, Profile.slot == "custom")
        )
        ruleset = run_sheet["ruleset"]
        ruleset_version = ruleset["version"]
        character_schema = ruleset["character_schema_version"]
        content_pack_id = "custom_lighthouse"
        content_pack_version = "1.0.0"
        module_id = run_sheet["id"]

        sheet = copy.deepcopy(DEMO_CHARACTER)
        character = Character(
            owner_id=user.id,
            profile_id=profile.id if profile else None,
            ruleset_id=ruleset["id"],
            ruleset_version=ruleset_version,
            schema_version=character_schema,
            content_pack_id=content_pack_id,
            content_pack_version=content_pack_version,
            name=sheet["name"],
            sheet_json=sheet,
            status="active",
            version=1,
        )
        session.add(character)
        session.flush()

        code = _room_code()
        while session.scalar(select(Room).where(Room.code == code)):
            code = _room_code()

        first_node = run_sheet["key_nodes"][0]["id"]
        room = Room(
            code=code,
            title=run_sheet["title"],
            host_id=user.id,
            status="lobby",
            dm_mode=False,
            difficulty=run_sheet["difficulty"],
            ruleset_id=ruleset["id"],
            ruleset_version=ruleset_version,
            character_schema_version=character_schema,
            content_pack_id=content_pack_id,
            content_pack_version=content_pack_version,
            module_id=module_id,
            host_profile_id=profile.id if profile else None,
            min_players=run_sheet["players"]["min"],
            recommended_players=run_sheet["players"]["recommended"],
            max_players=run_sheet["players"]["max"],
            time_target_min=run_sheet["duration"]["target_min"],
            run_sheet_json=run_sheet,
            state_json={
                "current_node_id": first_node,
                "resolved_nodes": [],
                "clues": [],
                "ending": None,
                "clock_min": 0,
                "turn_count": 0,
            },
            last_event_seq=0,
            updated_at=utcnow(),
        )
        session.add(room)
        session.flush()

        member = RoomMember(
            room_id=room.id,
            user_id=user.id,
            profile_id=profile.id if profile else None,
            role="host",
            is_ai=False,
            seat_no=1,
            ready=True,
            status="joined",
        )
        session.add(member)
        session.flush()

        session.add(
            RoomCharacter(
                room_id=room.id,
                member_id=member.id,
                character_id=character.id,
                ruleset_id=ruleset["id"],
                ruleset_version=ruleset_version,
                schema_version=character_schema,
                content_pack_id=content_pack_id,
                content_pack_version=content_pack_version,
                snapshot_json=copy.deepcopy(sheet),
                state_json=copy.deepcopy(sheet),
                snapshot_locked_at=utcnow(),
                approval_status="approved",
            )
        )
        session.add(
            Scene(
                room_id=room.id,
                name=run_sheet["scene"]["name"],
                map_mode="zone",
                external_id=run_sheet["scene"].get("id"),
                scene_json=run_sheet["scene"],
                version=1,
            )
        )
        self.append_event(
            session,
            room,
            "room.created",
            "system",
            "system",
            "system",
            None,
            {"title": room.title, "code": room.code},
        )
        return room

    def get_room(self, session: Session, room_id: int) -> Room | None:
        return session.get(Room, room_id)

    def prune_owned_rooms(
        self, session: Session, profile_id: int, keep: int
    ) -> list[int]:
        """测试阶段房间上限：保留最新 keep 个，删除其余旧房间及其子数据。"""
        keep = max(0, int(keep))
        room_ids_all = list(
            session.scalars(
                select(Room.id)
                .where(Room.host_profile_id == profile_id)
                .order_by(Room.created_at.asc())
            ).all()
        )
        room_ids = room_ids_all[: max(0, len(room_ids_all) - keep)]
        if not room_ids:
            return []
        # 先删子表，再删房间，避免外键约束失败。
        session.execute(delete(Event).where(Event.room_id.in_(room_ids)))
        session.execute(
            delete(InteractionEvent).where(InteractionEvent.room_id.in_(room_ids))
        )
        session.execute(delete(Feedback).where(Feedback.room_id.in_(room_ids)))
        session.execute(delete(TurnSnapshot).where(TurnSnapshot.room_id.in_(room_ids)))
        session.execute(delete(AgentJob).where(AgentJob.room_id.in_(room_ids)))
        session.execute(delete(SecretThread).where(SecretThread.room_id.in_(room_ids)))
        session.execute(delete(ItemInstance).where(ItemInstance.room_id.in_(room_ids)))
        session.execute(
            delete(RoomCharacter).where(RoomCharacter.room_id.in_(room_ids))
        )
        session.execute(delete(RoomMember).where(RoomMember.room_id.in_(room_ids)))
        session.execute(delete(Scene).where(Scene.room_id.in_(room_ids)))
        session.execute(
            delete(SessionArchive).where(SessionArchive.room_id.in_(room_ids))
        )
        session.execute(delete(Room).where(Room.id.in_(room_ids)))
        return room_ids

    def get_member(self, session: Session, room_id: int) -> RoomMember | None:
        return session.scalar(
            select(RoomMember)
            .where(RoomMember.room_id == room_id)
            .order_by(RoomMember.id)
        )

    def list_members(self, session: Session, room_id: int) -> list[RoomMember]:
        return list(
            session.scalars(
                select(RoomMember)
                .where(RoomMember.room_id == room_id)
                .order_by(RoomMember.seat_no, RoomMember.id)
            ).all()
        )

    def get_member_by_profile(
        self, session: Session, room_id: int, profile_id: int
    ) -> RoomMember | None:
        return session.scalar(
            select(RoomMember).where(
                RoomMember.room_id == room_id,
                RoomMember.profile_id == profile_id,
            )
        )

    def get_room_character(
        self, session: Session, room_id: int
    ) -> RoomCharacter | None:
        return session.scalar(
            select(RoomCharacter).where(RoomCharacter.room_id == room_id)
        )

    def get_room_character_for_member(
        self, session: Session, room_id: int, member_id: int
    ) -> RoomCharacter | None:
        return session.scalar(
            select(RoomCharacter).where(
                RoomCharacter.room_id == room_id,
                RoomCharacter.member_id == member_id,
            )
        )

    def get_profile(self, session: Session, profile_id: int) -> Profile | None:
        return session.get(Profile, profile_id)

    def get_scene(self, session: Session, room_id: int) -> Scene | None:
        return session.scalar(
            select(Scene).where(Scene.room_id == room_id).order_by(Scene.id)
        )

    def create_item(
        self,
        session: Session,
        room: Room,
        *,
        owner_profile_id: int | None,
        owner_member_id: int | None = None,
        container: str,
        item_type: str,
        name: str,
        description: str,
        uses_remaining: int | None,
        effects: list[dict[str, Any]] | None = None,
        visibility: str = "personal",
        node_id: str | None = None,
        clue_id: str | None = None,
        source_type: str = "",
        source_id: str = "",
    ) -> ItemInstance:
        item = ItemInstance(
            room_id=room.id,
            owner_profile_id=owner_profile_id,
            owner_member_id=owner_member_id,
            container=container,
            item_type=item_type,
            name=name,
            description=description,
            uses_remaining=uses_remaining,
            effects_json=copy.deepcopy(effects or []),
            visibility=visibility,
            node_id=node_id,
            clue_id=clue_id,
            source_type=source_type,
            source_id=source_id,
            status="active",
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(item)
        session.flush()
        return item

    def get_item(
        self, session: Session, room_id: int, item_id: int
    ) -> ItemInstance | None:
        return session.scalar(
            select(ItemInstance).where(
                ItemInstance.id == item_id,
                ItemInstance.room_id == room_id,
            )
        )

    def list_items(
        self,
        session: Session,
        room_id: int,
        *,
        profile_id: int | None = None,
        member_id: int | None = None,
        include_public: bool = True,
        container: str | None = None,
        status: str | None = "active",
    ) -> list[ItemInstance]:
        statement = select(ItemInstance).where(ItemInstance.room_id == room_id)
        if status:
            statement = statement.where(ItemInstance.status == status)
        if container:
            statement = statement.where(ItemInstance.container == container)
        visibility = []
        if profile_id is not None:
            visibility.append(ItemInstance.owner_profile_id == profile_id)
        if member_id is not None:
            visibility.append(ItemInstance.owner_member_id == member_id)
        if include_public:
            if profile_id is None:
                visibility.append(ItemInstance.container == "public")
            else:
                # 公共道具也尊重 visibility：单独/分头场景道具只对参与者可见。
                room = session.get(Room, room_id)
                membership = dict(
                    ((room.state_json or {}) if room else {}).get("scene_membership")
                    or {}
                )
                scene_id = membership.get(str(profile_id))
                item_vis = [
                    # personal 是旧版公共关键道具的错误落库值；
                    # 公共容器本身没有个人归属，按全队可见兜底。
                    ItemInstance.visibility.in_(("table", "public", "personal")),
                    ItemInstance.visibility == f"player:{profile_id}",
                ]
                if scene_id:
                    item_vis.append(ItemInstance.visibility == f"scene:{scene_id}")
                visibility.append(
                    and_(
                        ItemInstance.container == "public",
                        or_(*item_vis),
                    )
                )
        if visibility:
            statement = statement.where(or_(*visibility))
        return list(session.scalars(statement.order_by(ItemInstance.id)).all())

    def update_item(
        self, session: Session, item: ItemInstance, **fields: Any
    ) -> ItemInstance:
        for key, value in fields.items():
            if hasattr(item, key):
                setattr(item, key, value)
        item.updated_at = utcnow()
        session.add(item)
        return item

    @staticmethod
    def item_to_dict(
        item: ItemInstance, *, include_internal: bool = False
    ) -> dict[str, Any]:
        data = {
            "id": item.id,
            "room_id": item.room_id,
            "owner_profile_id": item.owner_profile_id,
            "owner_member_id": getattr(item, "owner_member_id", None),
            "container": item.container,
            "item_type": item.item_type,
            "name": item.name,
            "description": item.description,
            "uses_remaining": item.uses_remaining,
            "effects": list(item.effects_json or []),
            "visibility": item.visibility,
            "status": item.status,
            "created_at": item.created_at.isoformat() if item.created_at else "",
        }
        if include_internal:
            data.update(
                {
                    "node_id": item.node_id,
                    "clue_id": item.clue_id,
                    "source_type": item.source_type,
                    "source_id": item.source_id,
                }
            )
        return data

    def list_character_templates(self, session: Session) -> list[Any]:
        from app.infrastructure.db.models import CharacterTemplate

        return list(
            session.scalars(
                select(CharacterTemplate)
                .where(CharacterTemplate.status == "active")
                .order_by(CharacterTemplate.id)
            ).all()
        )

    def get_character_template(self, session: Session, key: str) -> Any:
        from app.infrastructure.db.models import CharacterTemplate

        return session.scalar(
            select(CharacterTemplate).where(CharacterTemplate.key == key)
        )

    def upsert_character_template(
        self,
        session: Session,
        *,
        key: str,
        label: str,
        aliases: list[str] | None = None,
        belief: str = "",
        secret_line: str = "",
        description: str = "",
        source: str = "custom",
        status: str = "active",
    ) -> Any:
        from app.infrastructure.db.models import CharacterTemplate

        template = self.get_character_template(session, key)
        if template is None:
            template = CharacterTemplate(key=key)
            session.add(template)
        template.label = label
        template.aliases_json = list(aliases or [])
        template.belief = belief
        template.secret_line = secret_line
        template.description = description
        template.source = source
        template.status = status
        template.updated_at = utcnow()
        session.flush()
        return template

    def create_character_agent_trace(
        self,
        session: Session,
        *,
        profile_id: int,
        room_id: int | None = None,
        character_id: int | None = None,
        provider: str = "",
        model: str = "",
        source: str = "model",
        request: dict[str, Any] | None = None,
        raw_output: dict[str, Any] | None = None,
        sheet: dict[str, Any] | None = None,
        fallback_fields: list[str] | None = None,
        field_sources: dict[str, str] | None = None,
        server_skills: list[str] | None = None,
        latency_ms: int = 0,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
        total_tokens: int = 0,
        cost_usd: float = 0.0,
        ready: bool = False,
    ) -> Any:
        from app.infrastructure.db.models import CharacterAgentTrace

        row = CharacterAgentTrace(
            profile_id=profile_id,
            room_id=room_id,
            character_id=character_id,
            provider=provider,
            model=model,
            source=source,
            request_json=copy.deepcopy(request or {}),
            raw_output_json=copy.deepcopy(raw_output or {}),
            sheet_json=copy.deepcopy(sheet or {}),
            fallback_fields_json=list(fallback_fields or []),
            field_sources_json=dict(field_sources or {}),
            server_skills_json=list(server_skills or []),
            latency_ms=int(latency_ms or 0),
            prompt_tokens=int(prompt_tokens or 0),
            completion_tokens=int(completion_tokens or 0),
            total_tokens=int(total_tokens or 0),
            cost_usd=float(cost_usd or 0.0),
            ready=bool(ready),
            created_at=utcnow(),
        )
        session.add(row)
        session.flush()
        return row

    def list_character_agent_traces(
        self, session: Session, profile_id: int, limit: int = 20
    ) -> list[dict[str, Any]]:
        from app.infrastructure.db.models import CharacterAgentTrace

        rows = session.scalars(
            select(CharacterAgentTrace)
            .where(CharacterAgentTrace.profile_id == profile_id)
            .order_by(CharacterAgentTrace.id.desc())
            .limit(max(1, min(200, limit)))
        ).all()
        return [self.character_agent_trace_to_dict(row) for row in rows]

    def list_all_character_agent_traces(
        self, session: Session, limit: int = 500
    ) -> list[dict[str, Any]]:
        from app.infrastructure.db.models import CharacterAgentTrace

        rows = session.scalars(
            select(CharacterAgentTrace)
            .order_by(CharacterAgentTrace.id.desc())
            .limit(max(1, min(2000, limit)))
        ).all()
        return [self.character_agent_trace_to_dict(row) for row in rows]

    def prune_character_agent_traces(
        self, session: Session, profile_id: int, keep: int = 50
    ) -> int:
        from app.infrastructure.db.models import CharacterAgentTrace

        keep = max(1, int(keep))
        stale_ids = list(
            session.scalars(
                select(CharacterAgentTrace.id)
                .where(CharacterAgentTrace.profile_id == profile_id)
                .order_by(CharacterAgentTrace.id.desc())
                .offset(keep)
            ).all()
        )
        if not stale_ids:
            return 0
        session.execute(
            delete(CharacterAgentTrace).where(CharacterAgentTrace.id.in_(stale_ids))
        )
        return len(stale_ids)

    @staticmethod
    def character_agent_trace_to_dict(row: Any) -> dict[str, Any]:
        return {
            "id": row.id,
            "profile_id": row.profile_id,
            "room_id": row.room_id,
            "character_id": row.character_id,
            "provider": row.provider,
            "model": row.model,
            "source": row.source,
            "request": dict(row.request_json or {}),
            "raw_output": dict(row.raw_output_json or {}),
            "sheet": dict(row.sheet_json or {}),
            "fallback_fields": list(row.fallback_fields_json or []),
            "field_sources": dict(row.field_sources_json or {}),
            "server_skills": list(row.server_skills_json or []),
            "latency_ms": int(row.latency_ms or 0),
            "prompt_tokens": int(row.prompt_tokens or 0),
            "completion_tokens": int(row.completion_tokens or 0),
            "total_tokens": int(row.total_tokens or 0),
            "cost_usd": float(row.cost_usd or 0.0),
            "ready": bool(row.ready),
            "created_at": row.created_at.isoformat() if row.created_at else "",
        }

    def create_warehouse_item(
        self,
        session: Session,
        user_id: int,
        *,
        profile_id: int | None = None,
        name: str,
        description: str = "",
        item_type: str = "persistent_item",
        uses_remaining: int | None = None,
        effects: list[dict[str, Any]] | None = None,
        source: str = "",
        container: str = "warehouse",
    ) -> WarehouseItem:
        item = WarehouseItem(
            user_id=user_id,
            profile_id=profile_id,
            container=container,
            name=name,
            description=description,
            item_type=item_type,
            uses_remaining=uses_remaining,
            effects_json=copy.deepcopy(effects or []),
            source=source,
            status="active",
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(item)
        session.flush()
        return item

    def list_warehouse_items(
        self,
        session: Session,
        user_id: int,
        profile_id: int,
        query: str = "",
        *,
        container: str = "warehouse",
    ) -> list[WarehouseItem]:
        statement = select(WarehouseItem).where(
            WarehouseItem.user_id == user_id,
            WarehouseItem.profile_id == profile_id,
            WarehouseItem.container == container,
            WarehouseItem.status == "active",
        )
        text = str(query or "").strip()
        if text:
            pattern = f"%{text}%"
            statement = statement.where(
                or_(
                    WarehouseItem.name.ilike(pattern),
                    WarehouseItem.description.ilike(pattern),
                )
            )
        return list(session.scalars(statement.order_by(WarehouseItem.id.desc())).all())

    def get_warehouse_item(
        self,
        session: Session,
        item_id: int,
        user_id: int | None = None,
        profile_id: int | None = None,
    ) -> WarehouseItem | None:
        statement = select(WarehouseItem).where(WarehouseItem.id == item_id)
        if user_id is not None:
            statement = statement.where(WarehouseItem.user_id == user_id)
        if profile_id is not None:
            statement = statement.where(WarehouseItem.profile_id == profile_id)
        return session.scalar(statement)

    def update_warehouse_item(
        self, session: Session, item: WarehouseItem, **fields: Any
    ) -> WarehouseItem:
        for key, value in fields.items():
            if hasattr(item, key):
                setattr(item, key, value)
        item.updated_at = utcnow()
        session.add(item)
        return item

    def append_warehouse_event(
        self,
        session: Session,
        user_id: int,
        action: str,
        *,
        item_id: int | None = None,
        from_container: str = "",
        to_container: str = "",
        room_id: int | None = None,
        profile_id: int | None = None,
        payload: dict[str, Any] | None = None,
    ) -> WarehouseEvent:
        event = WarehouseEvent(
            user_id=user_id,
            item_id=item_id,
            action=action,
            from_container=from_container,
            to_container=to_container,
            room_id=room_id,
            profile_id=profile_id,
            payload_json=copy.deepcopy(payload or {}),
            created_at=utcnow(),
        )
        session.add(event)
        session.flush()
        return event

    def list_warehouse_events(
        self,
        session: Session,
        user_id: int,
        profile_id: int,
        limit: int = 50,
        *,
        offset: int = 0,
        action: str | None = None,
    ) -> list[WarehouseEvent]:
        query = select(WarehouseEvent).where(
            WarehouseEvent.user_id == user_id,
            WarehouseEvent.profile_id == profile_id,
        )
        if action:
            query = query.where(WarehouseEvent.action == action)
        return list(
            session.scalars(
                query.order_by(WarehouseEvent.id.desc())
                .offset(max(0, int(offset)))
                .limit(max(1, min(200, int(limit))))
            ).all()
        )

    @staticmethod
    def warehouse_event_to_dict(event: WarehouseEvent) -> dict[str, Any]:
        return {
            "id": event.id,
            "item_id": event.item_id,
            "action": event.action,
            "from_container": event.from_container,
            "to_container": event.to_container,
            "room_id": event.room_id,
            "profile_id": event.profile_id,
            "payload": dict(event.payload_json or {}),
            "created_at": (event.created_at.isoformat() if event.created_at else ""),
        }

    @staticmethod
    def warehouse_item_to_dict(item: WarehouseItem) -> dict[str, Any]:
        return {
            "id": item.id,
            "profile_id": item.profile_id,
            "container": item.container,
            "name": item.name,
            "description": item.description,
            "item_type": item.item_type,
            "uses_remaining": item.uses_remaining,
            "effects": list(item.effects_json or []),
            "source": item.source,
            "status": item.status,
            "created_at": item.created_at.isoformat() if item.created_at else "",
        }

    def append_event(
        self,
        session: Session,
        room: Room,
        event_type: str,
        channel: str,
        visibility: str,
        author_type: str,
        author_id: int | None,
        payload: dict[str, Any],
        canon: bool = True,
    ) -> Event:
        # P1-4：在 Trace 上下文内写入的事件自动携带 trace_id/turn_id，
        # 不覆盖调用方已显式传入的值。
        if isinstance(payload, dict):
            from app.domain.trace import current_trace_context

            trace = current_trace_context()
            if trace is not None and trace.trace_id:
                payload = dict(payload)
                payload.setdefault("trace_id", trace.trace_id)
                if trace.turn_id:
                    payload.setdefault("turn_id", trace.turn_id)
        bind = session.get_bind()
        dialect = getattr(bind, "dialect", None)
        if dialect is not None and dialect.name == "mysql":
            # MySQL 多实例：锁房间行后再分配事件序号，避免两个进程
            # 同时读到旧值而生成重复 seq。
            current = session.execute(
                select(Room.last_event_seq).where(Room.id == room.id).with_for_update()
            ).scalar_one()
            room.last_event_seq = int(current or 0) + 1
        else:
            room.last_event_seq += 1
        event = Event(
            room_id=room.id,
            seq=room.last_event_seq,
            type=event_type,
            schema_version=1,
            channel=channel,
            visibility=visibility,
            author_type=author_type,
            author_id=author_id,
            canon=canon,
            ruleset_id=room.ruleset_id,
            ruleset_version=room.ruleset_version,
            payload_json=payload,
        )
        session.add(event)
        return event

    def list_messages(
        self,
        session: Session,
        room_id: int,
        *,
        include_dm: bool = False,
        profile_id: int | None = None,
        include_player_gm: bool = True,
        include_chat: bool = True,
    ) -> list[MessageView]:
        types = (
            "narrative.completed",
            "action.declared",
            "check.resolved",
            "system.message",
            "hint.offered",
            "secret.shared",
            "room.chat",
        )
        if include_player_gm:
            types = (*types, "gm.message", "gm.reply")
        if not include_chat:
            types = tuple(item for item in types if item != "room.chat")
        statement = select(Event).where(Event.room_id == room_id, Event.type.in_(types))
        if not include_dm:
            visible = [Event.visibility.in_(("table", "public"))]
            if profile_id is not None:
                visible.append(Event.visibility == f"player:{profile_id}")
                room = session.get(Room, room_id)
                membership = dict(
                    ((room.state_json or {}) if room else {}).get("scene_membership")
                    or {}
                )
                scene_id = membership.get(str(profile_id))
                if scene_id:
                    visible.append(Event.visibility == f"scene:{scene_id}")
            statement = statement.where(Event.channel != "dm", or_(*visible))
        events = session.scalars(statement.order_by(Event.seq)).all()
        room_row = session.get(Room, room_id)
        master_label = master_label_for_ruleset(
            getattr(room_row, "ruleset_id", "") if room_row else ""
        )
        messages: list[MessageView] = []
        for event in events:
            payload = event.payload_json or {}
            if event.type == "narrative.completed":
                # 叙事变体只保留在事件日志里；消息视图只暴露当前选中的正文，
                # 避免旧/新写法一起进入会话视图或上下文。
                display_payload = {
                    key: value for key, value in payload.items() if key != "variants"
                }
                messages.append(
                    MessageView(
                        id=event.id,
                        role=master_label,
                        kind="narration",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                        payload=display_payload,
                    )
                )
            elif event.type == "action.declared":
                messages.append(
                    MessageView(
                        id=event.id,
                        role=payload.get("author_name") or "玩家",
                        kind="player",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                    )
                )
            elif event.type == "check.resolved":
                messages.append(
                    MessageView(
                        id=event.id,
                        role="系统",
                        kind="dice",
                        text=payload.get("detail", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                        payload=payload,
                    )
                )
            elif event.type == "room.chat":
                # 准备阶段梗概只属于等待区聊天；开局后不进入行动/讨论消息流。
                if (
                    payload.get("phase") == "prep_synopsis"
                    and room_row is not None
                    and room_row.status != "lobby"
                ):
                    continue
                messages.append(
                    MessageView(
                        id=event.id,
                        role=payload.get("author_name") or "玩家",
                        # 桌聊与行动分开：前端“讨论”标签只读这一类消息。
                        kind="chat",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                        payload={
                            key: payload.get(key)
                            for key in (
                                "target",
                                "from",
                                "ai",
                                "member_id",
                                "phase",
                                "source",
                                "ooc",
                                "state_unchanged",
                                "guarded",
                                "guard_issues",
                            )
                            if payload.get(key) is not None
                        },
                    )
                )
            elif event.type == "secret.shared":
                messages.append(
                    MessageView(
                        id=event.id,
                        role=payload.get("author_name") or "玩家",
                        kind="player",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                    )
                )
            elif event.type == "gm.reply":
                messages.append(
                    MessageView(
                        id=event.id,
                        role="你",
                        kind="player",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                    )
                )
            elif event.type == "gm.message":
                messages.append(
                    MessageView(
                        id=event.id,
                        role=f"{master_label} 密语",
                        kind="gm",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                        payload=payload,
                    )
                )
            elif event.type == "hint.offered":
                # 玩家消息只保留给玩家看的提示文本；reason/strategy 等
                # 调试字段保留在事件流与快照中，不进入玩家消息视图。
                messages.append(
                    MessageView(
                        id=event.id,
                        role="提示",
                        kind="hint",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                        payload={"text": payload.get("text", "")},
                    )
                )
            else:
                messages.append(
                    MessageView(
                        id=event.id,
                        role="系统",
                        kind="system",
                        text=payload.get("text", ""),
                        created_at=(
                            event.created_at.isoformat() if event.created_at else ""
                        ),
                    )
                )
        return messages

    def list_events(self, session: Session, room_id: int) -> list[dict]:
        events = session.scalars(
            select(Event).where(Event.room_id == room_id).order_by(Event.seq)
        ).all()
        return [self._event_dict(event) for event in events]

    def list_visible_events(
        self,
        session: Session,
        room_id: int,
        *,
        after_seq: int = 0,
        profile_id: int | None = None,
        include_dm: bool = False,
    ) -> list[dict]:
        """玩家可见事件：排除 DM 频道，只保留 table/public/player:<id>。"""
        statement = select(Event).where(Event.room_id == room_id, Event.seq > after_seq)
        if not include_dm:
            visible = [Event.visibility.in_(("table", "public"))]
            if profile_id is not None:
                visible.append(Event.visibility == f"player:{profile_id}")
                room = session.get(Room, room_id)
                membership = dict(
                    ((room.state_json or {}) if room else {}).get("scene_membership")
                    or {}
                )
                scene_id = membership.get(str(profile_id))
                if scene_id:
                    visible.append(Event.visibility == f"scene:{scene_id}")
            statement = statement.where(Event.channel != "dm", or_(*visible))
        events = session.scalars(statement.order_by(Event.seq)).all()
        return [self._event_dict(event) for event in events]

    def _event_dict(self, event: Event) -> dict:
        return {
            "seq": event.seq,
            "type": event.type,
            "channel": event.channel,
            "visibility": event.visibility,
            "author_type": event.author_type,
            "canon": event.canon,
            "ruleset_id": event.ruleset_id,
            "ruleset_version": event.ruleset_version,
            "created_at": event.created_at.isoformat() if event.created_at else "",
            "payload": event.payload_json,
        }

    def list_memory_summaries(
        self, session: Session, room_id: int, limit: int = 2
    ) -> list[dict]:
        events = session.scalars(
            select(Event)
            .where(Event.room_id == room_id, Event.type == "memory.summary")
            .order_by(Event.seq.desc())
            .limit(limit)
        ).all()
        return [
            {"seq": event.seq, **(event.payload_json or {})}
            for event in reversed(events)
        ]

    def list_agent_trace(
        self,
        session: Session,
        room_id: int,
        *,
        ruleset_mode: str | None = None,
        ruleset_ids: list[str] | None = None,
        event_type: str | None = None,
        turn_id: str | None = None,
        include_interactions: bool = True,
    ) -> list[dict]:
        """Agent 调试追踪：工具调用、降级、问题决策、节点结算与交互埋点。

        ruleset_mode 用于三个相似游戏的调试过滤；房间本身只属于一个模式，
        传入不匹配的模式时返回空列表。
        """
        trace_types = (
            "agent.tool_call",
            "llm.fallback",
            "question.answered",
            "node.resolved",
            "narration.flagged",
            "secret.thread.opened",
            "secret.thread.resolved",
            "a2a.requested",
            "a2a.responded",
            "a2a.retried",
            "a2a.rejected",
            "a2a.failed",
            "a2a.feedback",
        )
        statement = select(Event).where(Event.room_id == room_id)
        if event_type:
            statement = statement.where(Event.type == event_type)
        else:
            statement = statement.where(Event.type.in_(trace_types))
        if ruleset_ids is not None:
            if not ruleset_ids:
                return []
            statement = statement.where(Event.ruleset_id.in_(ruleset_ids))
        events = session.scalars(statement.order_by(Event.seq)).all()

        items: list[tuple[str, int, dict]] = []
        for event in events:
            data = self._event_dict(event)
            if (
                turn_id
                and str((data.get("payload") or {}).get("turn_id") or "") != turn_id
            ):
                continue
            data["kind"] = "event"
            items.append((data["created_at"], int(event.seq), data))

        if include_interactions:
            interaction_statement = select(InteractionEvent).where(
                InteractionEvent.room_id == room_id
            )
            if ruleset_mode:
                interaction_statement = interaction_statement.where(
                    InteractionEvent.ruleset_mode == ruleset_mode
                )
            if turn_id:
                interaction_statement = interaction_statement.where(
                    InteractionEvent.turn_id == turn_id
                )
            rows = session.scalars(
                interaction_statement.order_by(InteractionEvent.id)
            ).all()
            for row in rows:
                items.append(
                    (
                        row.created_at.isoformat() if row.created_at else "",
                        int(row.id),
                        {
                            "kind": "interaction",
                            "type": f"interaction.{row.input_type}",
                            "id": row.id,
                            "turn_id": row.turn_id,
                            "input_type": row.input_type,
                            "mode": row.mode,
                            "ruleset_mode": row.ruleset_mode,
                            "node_id": row.node_id,
                            "source_id": row.source_id,
                            "selected_option": row.selected_option,
                            "selected_index": row.selected_index,
                            "decision_ms": row.decision_ms,
                            "client_decision_ms": row.client_decision_ms,
                            "response_ms": row.response_ms,
                            "edit_count": row.edit_count,
                            "check_outcome": row.check_outcome,
                            "node_resolved": bool(row.node_resolved),
                            "resolution_source": row.resolution_source,
                            "auto_resolved": bool(row.auto_resolved),
                            "fallback": bool(row.fallback),
                            "repeated": bool(row.repeated),
                            "llm_calls": row.llm_calls,
                            "prompt_tokens": row.prompt_tokens,
                            "completion_tokens": row.completion_tokens,
                            "total_tokens": row.total_tokens,
                            "assist_seq": row.assist_seq,
                            "created_at": (
                                row.created_at.isoformat() if row.created_at else ""
                            ),
                        },
                    )
                )
        items.sort(key=lambda item: (item[0], item[1]))
        return [item[2] for item in items]

    def list_gm_events(self, session: Session, room_id: int) -> list[dict]:
        """真人 GM 视图：所有玩家密语与 AI 辅助提示。"""
        events = session.scalars(
            select(Event)
            .where(
                Event.room_id == room_id,
                Event.type.in_(("gm.message", "gm.note")),
            )
            .order_by(Event.seq)
        ).all()
        return [self._event_dict(event) for event in events]

    def list_resolved_secret_threads(
        self, session: Session, room_id: int, profile_id: int | None
    ) -> list[dict]:
        if profile_id is None:
            return []
        threads = session.scalars(
            select(SecretThread)
            .where(
                SecretThread.room_id == room_id,
                SecretThread.profile_id == profile_id,
                SecretThread.status.in_(("resolved", "defaulted")),
            )
            .order_by(SecretThread.id)
        ).all()
        return [
            {
                "thread_id": thread.public_id,
                "status": thread.status,
                "public_safe_summary": (thread.resolution_json or {}).get(
                    "public_safe_summary", ""
                ),
                "effects": (thread.resolution_json or {}).get("effects", []),
                "constraints": (thread.resolution_json or {}).get("constraints", []),
            }
            for thread in threads
        ]

    def list_decisions(
        self, session: Session, room_id: int, limit: int = 5
    ) -> list[dict]:
        """次要节点决定：只给 AI GM 读取，不进入玩家可见消息。"""
        events = session.scalars(
            select(Event)
            .where(Event.room_id == room_id, Event.type == "question.answered")
            .order_by(Event.seq.desc())
            .limit(limit)
        ).all()
        return [
            {"seq": event.seq, **(event.payload_json or {})}
            for event in reversed(events)
        ]

    def list_memory_highlights(
        self, session: Session, room_id: int, limit: int = 8
    ) -> list[dict]:
        events = session.scalars(
            select(Event)
            .where(Event.room_id == room_id, Event.type == "memory.highlight")
            .order_by(Event.seq.desc())
            .limit(limit)
        ).all()
        return [
            {"seq": event.seq, **(event.payload_json or {})}
            for event in reversed(events)
        ]

    def lock_room(self, session: Session, room_id: int) -> Room | None:
        """行锁读取最新已提交房间行，供短事务内的受控写入使用。"""
        return session.execute(
            select(Room)
            .where(Room.id == int(room_id))
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

    @staticmethod
    def _merge_stale_json(
        base: dict,
        new: dict,
        latest: dict,
        *,
        room_id: int,
        expected: int,
        current: int,
    ) -> dict:
        """乐观并发冲突时按顶层字段做受控 patch，禁止旧快照整行覆盖新状态。

        只合并本写入相对 base 发生变化的字段；若同一字段同时被其他写入修改且
        值不同，或本写入删除的字段已被并发修改，则显式报冲突，不做静默覆盖。
        """
        changed = {
            key: value
            for key, value in new.items()
            if key not in base or base.get(key) != value
        }
        removed = [key for key in base if key not in new]
        conflicts: list[str] = []
        missing = object()
        for key, value in changed.items():
            base_value = base.get(key, missing)
            latest_value = latest.get(key, missing)
            if latest_value != base_value and latest_value != value:
                conflicts.append(key)
        for key in removed:
            base_value = base.get(key, missing)
            latest_value = latest.get(key, missing)
            if latest_value != base_value:
                conflicts.append(key)
        if conflicts:
            raise StaleRoomStateError(
                room_id, expected=expected, current=current, keys=conflicts
            )
        merged = copy.deepcopy(latest)
        for key in removed:
            merged.pop(key, None)
        for key, value in changed.items():
            merged[key] = copy.deepcopy(value)
        return merged

    def _write_room_json(
        self,
        session: Session,
        room: Room,
        *,
        state: dict | None = None,
        run_sheet: dict | None = None,
        expected_version: int | None = None,
    ) -> None:
        is_state = state is not None
        attr = "state_json" if is_state else "run_sheet_json"
        payload = state if is_state else run_sheet
        base_version = int(room.state_version or 0)
        if expected_version is not None and int(expected_version) != base_version:
            raise StaleRoomStateError(
                room.id,
                expected=int(expected_version),
                current=base_version,
            )
        base_payload = copy.deepcopy(getattr(room, attr) or {})
        new_payload = copy.deepcopy(payload or {})
        now_ts = utcnow()
        result = session.execute(
            update(Room)
            .where(Room.id == room.id, Room.state_version == base_version)
            .values(
                **{
                    attr: new_payload,
                    "state_version": base_version + 1,
                    "updated_at": now_ts,
                }
            )
            .execution_options(synchronize_session=False)
        )
        final_payload = new_payload
        final_version = base_version + 1
        if result.rowcount == 0:
            latest = self.lock_room(session, room.id)
            if latest is None:
                raise GameError("ROOM_NOT_FOUND", "房间不存在", 404)
            latest_payload = copy.deepcopy(getattr(latest, attr) or {})
            latest_version = int(latest.state_version or 0)
            merged = self._merge_stale_json(
                base_payload,
                new_payload,
                latest_payload,
                room_id=room.id,
                expected=base_version,
                current=latest_version,
            )
            now_ts = utcnow()
            session.execute(
                update(Room)
                .where(
                    Room.id == latest.id,
                    Room.state_version == latest_version,
                )
                .values(
                    **{
                        attr: merged,
                        "state_version": latest_version + 1,
                        "updated_at": now_ts,
                    }
                )
                .execution_options(synchronize_session=False)
            )
            final_payload = merged
            final_version = latest_version + 1
        # 保持当前会话对象与数据库新值一致，避免 expire 后对象在会话关闭后失联。
        set_committed_value(room, attr, final_payload)
        set_committed_value(room, "state_version", final_version)
        set_committed_value(room, "updated_at", now_ts)

    def update_state(
        self,
        session: Session,
        room: Room,
        state: dict,
        *,
        expected_version: int | None = None,
    ) -> None:
        """带乐观并发的 state_json 写入。

        条件更新要求版本未变化；版本冲突时按顶层字段做受控 patch 合并，
        只在同字段冲突时抛 StaleRoomStateError，避免旧快照覆盖新状态。
        """
        self._write_room_json(
            session, room, state=state, expected_version=expected_version
        )

    def update_run_sheet(
        self,
        session: Session,
        room: Room,
        run_sheet: dict,
        *,
        expected_version: int | None = None,
    ) -> None:
        """剧情图结构变更（如物化 recovery 节点）时整体深拷贝回写。

        SQLAlchemy 的 JSON 列不会感知原地修改，必须重新赋值才能落库。
        """
        self._write_room_json(
            session,
            room,
            run_sheet=run_sheet,
            expected_version=expected_version,
        )

    def patch_state(
        self,
        session: Session,
        room_id: int,
        patch: dict | None = None,
        *,
        drop_keys: tuple[str, ...] = (),
        mutator: Any = None,
    ) -> Room | None:
        """行锁读取最新状态后按字段 patch，供后台/异步写者避免旧快照覆盖。"""
        room = self.lock_room(session, room_id)
        if room is None:
            return None
        state = copy.deepcopy(room.state_json or {})
        if patch:
            state.update(copy.deepcopy(patch))
        for key in drop_keys:
            state.pop(key, None)
        if mutator is not None:
            mutated = mutator(state)
            if isinstance(mutated, dict):
                state = mutated
        self.update_state(session, room, state)
        return room

    def patch_run_sheet(
        self,
        session: Session,
        room_id: int,
        mutator: Any,
    ) -> Room | None:
        """行锁读取最新剧情图后做受控修改并回写。"""
        room = self.lock_room(session, room_id)
        if room is None:
            return None
        run_sheet = copy.deepcopy(room.run_sheet_json or {})
        mutated = mutator(run_sheet)
        if isinstance(mutated, dict):
            run_sheet = mutated
        self.update_run_sheet(session, room, run_sheet)
        return room

    def update_scene(self, session: Session, scene: Scene, scene_json: dict) -> None:
        scene.scene_json = copy.deepcopy(scene_json)
        scene.version += 1

    def update_character(
        self, session: Session, room_character: RoomCharacter, sheet: dict
    ) -> None:
        # 快照开局后冻结；实时状态写 state_json。旧数据没有 state_json 时回退快照。
        if room_character.state_json is not None:
            room_character.state_json = copy.deepcopy(sheet)
        else:
            room_character.snapshot_json = copy.deepcopy(sheet)

    def build_view(
        self,
        session: Session,
        room: Room,
        *,
        ruleset_info: dict[str, Any] | None = None,
        module_info: dict[str, Any] | None = None,
        character_panel: dict[str, Any] | None = None,
        actor_character: RoomCharacter | None = None,
        members: list[dict[str, Any]] | None = None,
        current_member_id: int | None = None,
        viewer_profile_id: int | None = None,
        ending_choices: list[dict[str, Any]] | None = None,
        state_override: dict[str, Any] | None = None,
    ) -> SessionView:
        room_character = actor_character or self.get_room_character(session, room.id)
        scene = self.get_scene(session, room.id)
        # 实时状态优先；旧数据没有 state_json 时回退冻结快照。
        sheet = (
            (room_character.state_json or room_character.snapshot_json)
            if room_character
            else {}
        ) or {}
        scene_json = (scene.scene_json if scene else None) or {}
        base_state = dict(
            state_override if state_override is not None else (room.state_json or {})
        )
        viewer_room_state = dict(base_state)
        membership = dict(viewer_room_state.get("scene_membership") or {})
        viewer_scene_id = (
            membership.get(str(viewer_profile_id))
            if viewer_profile_id is not None
            else None
        )
        scene_visible_zones: set[str] = set()
        map_json = scene_json
        scene_entity: dict[str, Any] = {}
        map_scene_name: str | None = None
        if viewer_scene_id:
            scene_entity = (viewer_room_state.get("scene_states") or {}).get(
                viewer_scene_id
            ) or {}
            scene_visible_zones = {
                str(item)
                for item in (
                    (scene_entity.get("state") or {}).get("visible_zones") or []
                )
            }
            if isinstance(scene_entity.get("map"), dict):
                map_json = scene_entity["map"]
            current_zone = str(scene_entity.get("scene_id") or "")
            map_scene_name = next(
                (
                    zone.get("name")
                    for zone in map_json.get("zones", [])
                    if zone.get("id") == current_zone
                ),
                None,
            )
        viewer_state = dict(base_state)
        # 迷雾按玩家单独计算：公共 reveal + 该玩家自己走过的区域。
        player_visible_zones = set(
            (viewer_state.get("player_visible_zones") or {}).get(str(viewer_profile_id))
            or []
        )
        shared_visible_zones = {
            str(item) for item in (viewer_state.get("visible_zones") or [])
        }
        zones = [
            MapZoneView(
                id=zone["id"],
                name=zone["name"],
                kind=zone.get("kind", "town"),
                visible=bool(zone.get("visible", True))
                or zone["id"] in scene_visible_zones
                or zone["id"] in shared_visible_zones
                or zone["id"] in player_visible_zones,
                space=(
                    dict(zone["space"]) if isinstance(zone.get("space"), dict) else None
                ),
            )
            for zone in map_json.get("zones", [])
        ]
        # 地图上渲染所有玩家：主地图隐藏正在单独行动的玩家，分头地图只展示
        # 同一场景的参与者。
        solo_positions = viewer_state.get("solo_positions") or {}
        membership = viewer_state.get("scene_membership") or {}
        raw_tokens = [
            token for token in map_json.get("tokens", []) if token.get("visible", True)
        ]
        aggregate_token = next(
            (
                token
                for token in raw_tokens
                if str(token.get("kind") or "player") == "player"
            ),
            None,
        )
        main_position = str(
            (aggregate_token or (raw_tokens[0] if raw_tokens else {})).get("position")
            or ""
        )
        member_list = [item for item in (members or []) if not item.get("is_gm")]
        if viewer_scene_id:
            participants = {
                int(item) for item in (scene_entity.get("participants") or [])
            }
            member_list = [
                item for item in member_list if item.get("profile_id") in participants
            ]
        else:
            member_list = [
                item
                for item in member_list
                if str(item.get("profile_id")) not in membership
            ]
        # 网格地图用内容包给出的坐标，不按队伍成员拆 token。
        if map_json.get("grid"):
            tokens = [
                MapTokenView(
                    id=token["id"],
                    name=token["name"],
                    position=token.get("position", ""),
                    visible=bool(token.get("visible", True)),
                    x=token.get("x"),
                    y=token.get("y"),
                    kind=str(token.get("kind") or "player"),
                    avatar_url=(
                        str(sheet.get("avatar") or "") or None if index == 0 else None
                    ),
                )
                for index, token in enumerate(raw_tokens)
            ]
        else:
            player_tokens = []
            for item in member_list:
                profile_id = item.get("profile_id")
                position = str(solo_positions.get(str(profile_id)) or main_position)
                player_tokens.append(
                    MapTokenView(
                        id=f"player_{profile_id or item.get('member_id')}",
                        name=str(
                            item.get("character_name")
                            or item.get("display_name")
                            or "玩家"
                        ),
                        position=position,
                        visible=True,
                        kind="player",
                        avatar_url=str(
                            item.get("character_avatar") or item.get("avatar_url") or ""
                        )
                        or None,
                    )
                )
            # 玩家 token 统一由房间成员生成：场景里历史遗留的
            # player_<member_id> / profile_<profile_id> token 容易停在旧位置，
            # 若继续返回会出现同名 token 同时出现在新旧区域的双份地图。
            tokens = player_tokens + [
                MapTokenView(
                    id=token["id"],
                    name=token["name"],
                    position=token.get("position", ""),
                    visible=bool(token.get("visible", True)),
                    x=token.get("x"),
                    y=token.get("y"),
                    kind=str(token.get("kind") or "player"),
                )
                for token in raw_tokens
                if token is not aggregate_token
                and not str(token.get("id") or "").startswith(("player_", "profile_"))
            ]
        # NPC 位置是共享世界状态：只渲染在已可见区域，避免泄露未探索地点。
        visible_zone_ids = {zone.id for zone in zones if zone.visible}
        npc_positions = viewer_room_state.get("npc_positions") or {}
        npc_data = {
            str(npc.get("id")): npc
            for npc in (room.run_sheet_json or {}).get("npcs") or []
            if isinstance(npc, dict) and npc.get("id")
        }
        existing_token_ids = {token.id for token in tokens}
        for npc_id, zone_id in npc_positions.items():
            zone_id = str(zone_id or "")
            npc = npc_data.get(str(npc_id)) or {}
            avatar = str(npc.get("avatar") or "") or None
            zone_visible = not visible_zone_ids or zone_id in visible_zone_ids
            # 内容包可以在 scene.tokens 里预置 NPC token；有预置就原地更新，
            # 避免同时出现 mrs_vale 与 npc_mrs_vale 两个标记。
            existing = next(
                (token for token in tokens if token.id == str(npc_id)), None
            )
            if existing is not None:
                if zone_id and zone_visible:
                    existing.position = zone_id
                    existing.visible = True
                    existing.kind = "npc"
                    existing.avatar_url = avatar
                continue
            token_id = f"npc_{npc_id}"
            if not zone_id or token_id in existing_token_ids or not zone_visible:
                continue
            tokens.append(
                MapTokenView(
                    id=token_id,
                    name=str(npc.get("name") or npc_id),
                    position=zone_id,
                    visible=True,
                    kind="npc",
                    avatar_url=avatar,
                )
            )
        # 旧扁平字段只做兼容展示；新前端应使用 character_panel。
        # 不同规则系统的资源位置不同：v1 在顶层，CoC 在 derived，DnD 在 derived。
        derived = sheet.get("derived") or {}
        background = sheet.get("background")
        if isinstance(background, dict):
            story = (
                sheet.get("story")
                or background.get("personal_description", "")
                or background.get("ideology", "")
            )
        else:
            story = sheet.get("story") or background or ""
        attributes = (
            sheet.get("attributes")
            or sheet.get("characteristics")
            or sheet.get("abilities")
            or {}
        )
        character = CharacterView(
            name=sheet.get("name") or "未选择角色",
            hp=int(sheet.get("hp", derived.get("hp", 0))),
            max_hp=int(sheet.get("max_hp", derived.get("max_hp", 0))),
            sanity=int(sheet.get("sanity", derived.get("san", 0))),
            max_sanity=int(sheet.get("max_sanity", derived.get("max_san", 0))),
            attributes=dict(attributes),
            skills=dict(sheet.get("skills", {})),
            inventory=list(sheet.get("inventory") or sheet.get("equipment") or []),
            story=str(story),
            avatar=sheet.get("avatar"),
        )
        state = dict(base_state)
        state["world_clock_min"] = int(state.get("world_clock_min") or 0)
        self_status = None
        if actor_character is not None and current_member_id is not None:
            derived_self = sheet.get("derived") or {}
            sheet_combat = sheet.get("combat") or {}
            self_status = {
                "hp": int(derived_self.get("hp", sheet.get("hp", 0)) or 0),
                "max_hp": int(
                    derived_self.get("max_hp", sheet.get("max_hp", 0)) or 0
                ),
                "conditions": list(sheet.get("conditions") or []),
                "lifecycle_status": str(sheet.get("lifecycle_status") or ""),
                "first_aid_used": bool(sheet_combat.get("first_aid_used")),
            }
        combat_state = state.get("combat")
        if isinstance(combat_state, dict):
            # 前端只消费脱敏摘要，不返回敌方内部 data 与完整持久化结构。
            combat_view = combat_summary(combat_state)
            if current_member_id is not None:
                viewer_id = f"pc:{current_member_id}"
                viewer_entry = next(
                    (
                        item
                        for item in (combat_view.get("combatants") or [])
                        if item.get("id") == viewer_id
                    ),
                    None,
                )
                if viewer_entry is not None:
                    derived_sheet = sheet.get("derived") or {}
                    viewer_combat = dict(sheet.get("combat") or {})
                    combat_view["viewer"] = {
                        "combatant_id": viewer_id,
                        "is_current": str(combat_view.get("current_id") or "")
                        == viewer_id,
                        "hp": int(
                            derived_sheet.get("hp", sheet.get("hp", 0)) or 0
                        ),
                        "max_hp": int(
                            derived_sheet.get("max_hp", sheet.get("max_hp", 0))
                            or 0
                        ),
                        "conditions": list(sheet.get("conditions") or []),
                        "lifecycle_status": str(
                            sheet.get("lifecycle_status") or ""
                        ),
                        "first_aid_used": bool(
                            viewer_combat.get("first_aid_used")
                        ),
                    }
            state["combat"] = combat_view
        # 终局抉择由应用层根据当前节点与线索实时计算，不持久化进房间状态。
        state.pop("ending_choices", None)
        if ending_choices:
            state["ending_choices"] = list(ending_choices)
        # 旧 state_json 里的线程仅做兼容清理，不再作为运行时来源。
        state.pop("secret_threads", None)
        secret_thread = None
        if current_member_id is not None:
            thread = session.scalar(
                select(SecretThread).where(
                    SecretThread.room_id == room.id,
                    SecretThread.member_id == current_member_id,
                    SecretThread.status.in_(("open", "chatting")),
                )
            )
            if thread is not None:
                secret_thread = {
                    "id": thread.public_id,
                    "question": thread.reason,
                    "options": list(thread.options_json or []),
                    "suggested": thread.suggested,
                    "status": thread.status,
                    "deadline_node_id": thread.deadline_node_id,
                }
        pending_question = state.pop("pending_question", None)
        if (
            isinstance(pending_question, dict)
            and current_member_id is not None
            and int(pending_question.get("member_id") or 0) == int(current_member_id)
        ):
            question = pending_question
        else:
            question = None
        # 真实游玩时长：开局后按开始时间计算；已结束则冻结在 ended_at，
        # 避免玩家停留在结束页时计时器继续增长。
        started_at = _as_utc(room.started_at)
        ended_at = _as_utc(room.ended_at)
        elapsed_sec = 0
        if started_at is not None:
            elapsed_end = ended_at or utcnow()
            elapsed_sec = max(0, int((elapsed_end - started_at).total_seconds()))
        narration_nouns = _collect_narration_nouns(
            dict(room.run_sheet_json or {}),
            zones=zones,
            tokens=tokens,
            sheet=sheet,
            members=member_list,
            items=self.list_items(
                session,
                room.id,
                profile_id=viewer_profile_id,
                include_public=True,
            ),
            state=viewer_room_state,
        )
        return SessionView(
            session_id=room.id,
            title=room.title,
            status=room.status,
            clock_min=int(state.get("clock_min", 0)),
            target_min=room.time_target_min,
            character=character,
            map=MapView(
                zones=zones,
                tokens=tokens,
                mode=scene.map_mode if scene else "zone",
                grid=map_json.get("grid"),
                scene_id=viewer_scene_id,
                scene_name=map_scene_name,
                space=(
                    dict(map_json["space"])
                    if isinstance(map_json.get("space"), dict)
                    else None
                ),
            ),
            messages=self.list_messages(session, room.id, profile_id=viewer_profile_id),
            ended=room.status == "ended",
            ending=state.get("ending"),
            state=state,
            ruleset=ruleset_info,
            module=module_info,
            character_panel=character_panel,
            members=members or [],
            current_member_id=current_member_id,
            last_seq=room.last_event_seq,
            dm_mode=bool(room.dm_mode),
            min_players=int(room.min_players or 1),
            recommended_players=int(room.recommended_players or 1),
            max_players=int(room.max_players or 4),
            question=question,
            secret_thread=secret_thread,
            narration_nouns=narration_nouns,
            started_at=_iso_utc(room.started_at),
            ended_at=_iso_utc(room.ended_at),
            elapsed_sec=elapsed_sec,
            self_status=self_status,
        )
