from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# SQLite 自增需要 INTEGER PRIMARY KEY，MySQL 用 BIGINT AUTO_INCREMENT。
BigIntPK = BigInteger().with_variant(Integer, "sqlite")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "user"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(String(12), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class RuleSet(Base):
    """规则系统目录（内核/规则适配层注册的三种规则系统）。"""

    __tablename__ = "ruleset"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    family: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class RuleSetVersion(Base):
    """规则系统的具体版本；房间与角色绑定到这里。"""

    __tablename__ = "ruleset_version"
    __table_args__ = (
        UniqueConstraint("ruleset_id", "version", name="uq_ruleset_version"),
        Index(
            "ix_ruleset_version_default",
            "ruleset_id",
            "status",
            "is_default",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(16), nullable=False)
    engine_key: Mapped[str] = mapped_column(String(64), nullable=False)
    character_schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="active", nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    capabilities_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    license_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Profile(Base):
    """账号下的独立档案：每个规则模式一条。"""

    __tablename__ = "profile"
    __table_args__ = (
        UniqueConstraint("user_id", "slot", name="uq_profile_user_slot"),
        Index("ix_profile_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    slot: Mapped[str] = mapped_column(String(64), nullable=False)
    family: Mapped[str] = mapped_column(String(32), nullable=False)
    display_name: Mapped[str] = mapped_column(String(64), nullable=False)
    avatar_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    preferences_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserIdentity(Base):
    """登录身份占位表：本轮不实现邮箱密码，但数据结构先留好。"""

    __tablename__ = "user_identity"
    __table_args__ = (
        UniqueConstraint(
            "provider", "provider_user_id", name="uq_identity_provider_user"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    provider_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_normalized: Mapped[str | None] = mapped_column(
        String(255), nullable=True, unique=True
    )
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    last_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class UserPreference(Base):
    """账号级偏好；具体档案的偏好放 profile.preferences_json。"""

    __tablename__ = "user_preference"

    user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    active_profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    language: Mapped[str] = mapped_column(String(16), default="zh-CN", nullable=False)
    content_rating: Mapped[str] = mapped_column(
        String(16), default="mature", nullable=False
    )
    preferred_ruleset: Mapped[str | None] = mapped_column(String(32), nullable=True)
    preferred_genre: Mapped[str | None] = mapped_column(String(32), nullable=True)
    preferred_difficulty: Mapped[str | None] = mapped_column(String(16), nullable=True)
    voice_mode: Mapped[str] = mapped_column(String(16), default="off", nullable=False)
    accessibility_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    privacy_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    notification_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    blocked_tags_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Room(Base):
    __tablename__ = "room"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(8), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(80), nullable=False)
    host_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="lobby", nullable=False)
    dm_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    difficulty: Mapped[str] = mapped_column(
        String(16), default="standard", nullable=False
    )
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False)
    # 房间开局时锁定规则版本与内容包；旧字段继续保留以兼容历史数据。
    ruleset_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    character_schema_version: Mapped[str | None] = mapped_column(
        String(16), nullable=True
    )
    content_pack_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_pack_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    module_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    host_profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    visibility: Mapped[str] = mapped_column(
        String(16), default="public", nullable=False
    )
    allow_late_join: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    allow_custom_character: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False
    )
    tags_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    story_source: Mapped[str] = mapped_column(
        String(16), default="preset", nullable=False
    )
    min_players: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    recommended_players: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    max_players: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    time_target_min: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    run_sheet_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    state_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    # 房间 JSON 状态乐观并发版本：每次 state_json/run_sheet_json 写入 +1。
    state_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_event_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class RoomMember(Base):
    __tablename__ = "room_member"
    __table_args__ = (
        UniqueConstraint("room_id", "seat_no", name="uq_room_member_seat"),
        UniqueConstraint("room_id", "profile_id", name="uq_room_member_profile"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    user_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # 档案是房间座位的实际身份；AI 成员可以为空。
    profile_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    role: Mapped[str] = mapped_column(String(16), default="player", nullable=False)
    is_ai: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    seat_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    ready: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="joined", nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class SecretThread(Base):
    """每名玩家的暗线线程：独立上下文、私聊频道与紧凑结果回注。"""

    __tablename__ = "secret_thread"
    __table_args__ = (
        UniqueConstraint("public_id", name="uq_secret_thread_public_id"),
        Index("ix_secret_thread_room_status", "room_id", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    public_id: Mapped[str] = mapped_column(String(32), nullable=False)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    member_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    profile_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    scene_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    deadline_node_id: Mapped[str] = mapped_column(
        String(64), default="", nullable=False
    )
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    public_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    secret_line: Mapped[str] = mapped_column(Text, default="", nullable=False)
    options_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    suggested: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    default_choice: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    turn: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    resolution_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    resolved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class RoomActionLock(Base):
    """跨进程的房间行动租约；过期可被新行动抢占。"""

    __tablename__ = "room_action_lock"

    room_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    owner: Mapped[str] = mapped_column(String(128), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    acquired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )


class AgentJob(Base):
    """持久化 Agent 任务 outbox：暗线/标题/故事预取/行动选项/记忆摘要/故事链路等。"""

    __tablename__ = "agent_job"
    __table_args__ = (
        Index("ix_agent_job_status_available", "status", "available_at"),
        Index("ix_agent_job_priority_status", "status", "priority", "available_at"),
        UniqueConstraint(
            "room_id",
            "kind",
            "idempotency_key",
            name="uq_agent_job_idempotency",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=300, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class Character(Base):
    __tablename__ = "character"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    # owner_id 保留用于账号级统计；profile_id 是角色库的实际归属。
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    profile_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False)
    ruleset_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    content_pack_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_pack_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    sheet_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    # 角色来源：lobby（大厅创建）/ room（房间内创建）/ retained（赛后保留）。
    origin: Mapped[str] = mapped_column(
        String(16), default="lobby", nullable=False, server_default="lobby"
    )
    # 角色标签：目前用于标记 retained，后续可扩展。
    tags_json: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False, server_default="[]"
    )
    is_favorite: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default="0"
    )
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)
    # 完成过的冒险次数；绑定角色，不挂档案。开局不改，冒险结束 +1。
    adventure_count: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False, server_default="0"
    )
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CharacterRevision(Base):
    """角色卡历史版本；赛后回写与规则升级都追加新版本，不改旧行。"""

    __tablename__ = "character_revision"
    __table_args__ = (
        UniqueConstraint(
            "character_id", "version", name="uq_character_revision_version"
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    character_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    sheet_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(16), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    change_note: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class CharacterTemplate(Base):
    """可复用的角色职业模板：Agent 只读取/调用，不把模板写死在代码里。"""

    __tablename__ = "character_template"
    __table_args__ = (
        UniqueConstraint("key", name="uq_character_template_key"),
        Index("ix_character_template_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(64), nullable=False)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    aliases_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    belief: Mapped[str] = mapped_column(Text, default="", nullable=False)
    secret_line: Mapped[str] = mapped_column(Text, default="", nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="builtin", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class CharacterAgentTrace(Base):
    """角色 Agent 单次对话追踪：原始模型输出、合并后 sheet、fallback 字段。"""

    __tablename__ = "character_agent_trace"
    __table_args__ = (Index("ix_character_agent_trace_profile", "profile_id", "id"),)

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    profile_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    room_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    character_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    provider: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="model", nullable=False)
    request_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    raw_output_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sheet_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    fallback_fields_json: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    field_sources_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    server_skills_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    ready: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class RoomCharacter(Base):
    __tablename__ = "room_character"
    __table_args__ = (
        UniqueConstraint("room_id", "member_id", name="uq_room_character_member"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    member_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    character_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # 快照在开局时冻结；实时状态写 state_json，避免回放时被改写。
    ruleset_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ruleset_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    schema_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    content_pack_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_pack_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    state_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # 角色背景/暗线是否提交给对局主持 Agent（story_agent 兼容值）或人类 KP：none / story_agent / kp。
    # 保留角色默认 none；角色中心与局内创建角色默认注入。
    story_injection: Mapped[str] = mapped_column(
        String(16), default="story_agent", nullable=False
    )
    snapshot_locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_status: Mapped[str] = mapped_column(
        String(16), default="approved", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class ItemInstance(Base):
    """局内道具实例：个人背包 / 公共背包。

    P0.3 只做“创建与查询”；使用、消耗、效果应用与退出回滚后续接入。
    """

    __tablename__ = "item_instance"
    __table_args__ = (
        Index("ix_item_room_container", "room_id", "container"),
        Index("ix_item_room_owner", "room_id", "owner_profile_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    # 个人道具归属获得者；公共道具为空。真人用 profile_id，AI 同伴用 member_id。
    owner_profile_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    owner_member_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    container: Mapped[str] = mapped_column(
        String(16), default="personal", nullable=False
    )
    item_type: Mapped[str] = mapped_column(
        String(16), default="session_item", nullable=False
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 个人道具有次数；公共道具为空。
    uses_remaining: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effects_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    visibility: Mapped[str] = mapped_column(
        String(64), default="personal", nullable=False
    )
    node_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    clue_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    source_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # active / consumed / discarded；P0.3 只用 active。
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class WarehouseItem(Base):
    """故事外仓库：账号级持久道具，不绑定角色。"""

    __tablename__ = "warehouse_item"
    __table_args__ = (
        Index("ix_warehouse_user_status", "user_id", "status"),
        Index(
            "ix_warehouse_user_container_status",
            "user_id",
            "container",
            "status",
        ),
        Index(
            "ix_warehouse_profile_container_status",
            "profile_id",
            "container",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    # 资产按档案隔离；历史数据可能为 NULL，查询时自然不可见。
    profile_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    # warehouse：故事外仓库；backpack：账号背包。
    container: Mapped[str] = mapped_column(
        String(16), default="warehouse", nullable=False
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    item_type: Mapped[str] = mapped_column(
        String(16), default="persistent_item", nullable=False
    )
    uses_remaining: Mapped[int | None] = mapped_column(Integer, nullable=True)
    effects_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    source: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class WarehouseEvent(Base):
    """账号级道具操作审计：移动、带入/带出、删除。"""

    __tablename__ = "warehouse_event"
    __table_args__ = (
        Index("ix_warehouse_event_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    item_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    from_container: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    to_container: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class InteractionEvent(Base):
    """结构化交互埋点：记录玩家输入、选项、耗时与系统反馈。

    与分析报表解耦，不写暗线原文、DM 私密内容或邮箱。
    """

    __tablename__ = "interaction_event"
    __table_args__ = (
        Index("ix_interaction_room_created", "room_id", "created_at"),
        Index("ix_interaction_room_type", "room_id", "input_type"),
        Index("ix_interaction_room_ruleset_mode", "room_id", "ruleset_mode"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    # 同一回合的输入、提问与系统反馈共享 turn_id。
    turn_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    # mode 是主持模式（ai_gm / host_gm）；ruleset_mode 是三个游戏（coc/dnd/custom）。
    mode: Mapped[str] = mapped_column(String(16), default="ai_gm", nullable=False)
    ruleset_mode: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    ruleset_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    content_pack_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    module_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    node_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # 只存哈希后的内部档案标识，不写邮箱或公开 ID。
    profile_id_hash: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    # free_text / option / quick_action / secret_reply / gm_assist /
    # gm_narration / question_prompt / node_enter
    input_type: Mapped[str] = mapped_column(String(24), nullable=False)
    action_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    options_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    selected_option: Mapped[str] = mapped_column(
        String(255), default="", nullable=False
    )
    selected_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 题目/暗线线程等来源 ID；暗线只留 ID，不留内容。
    source_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    # decision_ms：服务端口径展示到作答；client_decision_ms：客户端自报耗时。
    decision_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    client_decision_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    edit_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    response_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    narration_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    check_outcome: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    node_resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 节点由 LLM resolve_node 推进，还是服务端确定性兜底推进。
    resolution_source: Mapped[str] = mapped_column(
        String(16), default="", nullable=False
    )
    auto_resolved: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    fallback: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    repeated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # 本回合 LLM 调用与 token 用量；Mock 下 token 为 0。
    llm_calls: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # GM 旁白是否来自某条 AI 辅助建议（存 gm.assist 事件 seq）。
    assist_seq: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class TurnSnapshot(Base):
    """单回合调试快照：只读归档输入、路由、RAG、LLM 输出与节点结果。

    与 interaction_event 互补：interaction_event 偏结构化行为指标，
    turn_snapshot 偏 Agent 诊断所需的完整回合上下文。
    """

    __tablename__ = "turn_snapshot"
    __table_args__ = (
        Index("ix_turn_snapshot_room_created", "room_id", "created_at"),
        Index("ix_turn_snapshot_room_turn", "room_id", "turn_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    turn_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="ai_gm", nullable=False)
    ruleset_mode: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    node_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    intent_label: Mapped[str] = mapped_column(
        String(32), default="unclassified", nullable=False
    )
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class Feedback(Base):
    """赛后/节点主观反馈；与分析事件分表，便于单独关闭或清理。"""

    __tablename__ = "feedback"
    __table_args__ = (
        Index("ix_feedback_room_target", "room_id", "target_type", "target_id"),
        # 同一玩家对同一对象的同一维度只保留最新评分。
        UniqueConstraint(
            "room_id",
            "profile_id_hash",
            "target_type",
            "target_id",
            "dimension",
            name="uq_feedback_room_target_dimension",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    profile_id_hash: Mapped[str] = mapped_column(
        String(32), default="", nullable=False, index=True
    )
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    dimension: Mapped[str] = mapped_column(String(32), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    comment: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, index=True
    )


class Event(Base):
    __tablename__ = "event"
    __table_args__ = (
        UniqueConstraint("room_id", "seq", name="uq_event_room_seq"),
        Index("ix_event_room_type_seq", "room_id", "type", "seq"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    channel: Mapped[str] = mapped_column(String(8), default="table", nullable=False)
    visibility: Mapped[str] = mapped_column(String(24), default="table", nullable=False)
    author_type: Mapped[str] = mapped_column(
        String(16), default="system", nullable=False
    )
    author_id: Mapped[int | None] = mapped_column(BigIntPK, nullable=True)
    canon: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    # 新事件写入规则版本；历史事件保持 NULL，回放时按 room 的 pin 解析。
    ruleset_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ruleset_version: Mapped[str | None] = mapped_column(String(16), nullable=True)
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Scene(Base):
    __tablename__ = "scene"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    map_mode: Mapped[str] = mapped_column(String(16), default="zone", nullable=False)
    # 模组内的字符串 scene id，便于回放与内容包映射。
    external_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scene_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class SessionArchive(Base):
    """对局档案：挂档案（profile），而不是只挂账号。"""

    __tablename__ = "session_archive"
    __table_args__ = (
        UniqueConstraint("profile_id", "room_id", name="uq_archive_profile_room"),
        Index(
            "ix_archive_profile_status_ended",
            "profile_id",
            "status",
            "ended_at",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    profile_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(80), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    transcript_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    character_snapshots_json: Mapped[dict] = mapped_column(
        JSON, default=dict, nullable=False
    )
    run_sheet_summary: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False)
    ruleset_version: Mapped[str] = mapped_column(String(16), nullable=False)
    content_pack_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    content_pack_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class NarrativeArtifact(Base):
    """叙事质量中台数据子中台：上传/平台回传的完整故事 Markdown 制品。"""

    __tablename__ = "narrative_artifact"
    __table_args__ = (
        Index("ix_narrative_artifact_hash_created", "content_hash", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="uploaded_markdown", nullable=False)
    content_md: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class NarrativeEvaluation(Base):
    """叙事质量中台评测记录：每次完整 `.md` 评测一个独立版本并保留血缘。"""

    __tablename__ = "narrative_evaluation"
    __table_args__ = (
        Index("ix_narrative_eval_artifact_created", "artifact_id", "created_at"),
        Index("ix_narrative_eval_previous", "previous_evaluation_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    artifact_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    previous_evaluation_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    status: Mapped[str] = mapped_column(String(24), default="completed", nullable=False)
    rubric_version: Mapped[str] = mapped_column(String(48), nullable=False)
    prompt_version: Mapped[str] = mapped_column(String(64), nullable=False)
    model: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    report_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class NarrativeExperience(Base):
    """脱敏后的跨故事叙事经验卡；按维度/模式/约束指纹聚合去重。"""

    __tablename__ = "narrative_experience"
    __table_args__ = (
        UniqueConstraint(
            "dimension",
            "pattern_key",
            "constraint_fingerprint",
            name="uq_narrative_experience_key",
        ),
        Index("ix_narrative_experience_dimension", "dimension", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    evaluation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    artifact_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    source: Mapped[str] = mapped_column(String(24), default="evaluation", nullable=False)
    dimension: Mapped[str] = mapped_column(String(48), nullable=False)
    pattern_key: Mapped[str] = mapped_column(String(96), nullable=False)
    constraint_fingerprint: Mapped[str] = mapped_column(String(32), nullable=False)
    pattern: Mapped[str] = mapped_column(Text, default="", nullable=False)
    principle: Mapped[str] = mapped_column(Text, default="", nullable=False)
    constraint_text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    check_hint: Mapped[str] = mapped_column(Text, default="", nullable=False)
    occurrences: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="candidate", nullable=False)
    review_history_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class NarrativeQualityJob(Base):
    """叙事质量中台任务队列：批量评测/自动改写的持久化 outbox。"""

    __tablename__ = "narrative_quality_job"
    __table_args__ = (
        Index("ix_narrative_quality_job_status_available", "status", "available_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, nullable=False
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    locked_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class NarrativeRegressionSuite(Base):
    """跨故事回归集：一组结构化新故事用例，含 regression / holdout 划分。"""

    __tablename__ = "narrative_regression_suite"
    __table_args__ = (
        UniqueConstraint("name", name="uq_narrative_regression_suite_name"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    cases_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class NarrativeRegressionRun(Base):
    """回归长跑一次运行：基线/候选制品、评测与决策血缘。"""

    __tablename__ = "narrative_regression_run"
    __table_args__ = (
        Index("ix_narrative_regression_run_suite_created", "suite_id", "created_at"),
        Index("ix_narrative_regression_run_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    suite_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    trigger: Mapped[str] = mapped_column(String(24), default="manual", nullable=False)
    baseline_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    experience_mode: Mapped[str] = mapped_column(
        String(16), default="active", nullable=False
    )
    active_experience_fingerprint: Mapped[str] = mapped_column(
        String(32), default="", nullable=False
    )
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    result_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class NarrativeExperienceAttribution(Base):
    """经验卡单卡归因结果：去掉某条经验后的配对消融效果。"""

    __tablename__ = "narrative_experience_attribution"
    __table_args__ = (
        Index(
            "ix_narrative_attr_suite_created",
            "suite_id",
            "created_at",
        ),
        Index("ix_narrative_attr_experience", "experience_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    suite_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reference_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    experience_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    dimension: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    ablation_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    contribution_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    score_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    pass_rate_delta: Mapped[float | None] = mapped_column(Float, nullable=True)
    hard_failed_delta: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decision: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    report_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class NarrativeHoldoutArchive(Base):
    """被轮换封存的留出集版本档案。"""

    __tablename__ = "narrative_holdout_archive"
    __table_args__ = (
        Index("ix_narrative_holdout_archive_suite", "suite_id", "epoch"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    suite_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    suite_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    epoch: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    cases_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    reason: Mapped[str] = mapped_column(Text, default="", nullable=False)
    archived_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class NarrativePlaytestReport(Base):
    """真实对局试玩报告：逐回合采集的对局体验指标。"""

    __tablename__ = "narrative_playtest_report"
    __table_args__ = (
        Index("ix_narrative_playtest_created", "created_at"),
        Index("ix_narrative_playtest_artifact", "artifact_id"),
        Index("ix_narrative_playtest_regression_run", "regression_run_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    artifact_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    evaluation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    regression_run_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    case_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    turns: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    model: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    playtest_version: Mapped[str] = mapped_column(
        String(32), default="playtest.v1", nullable=False
    )
    report_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class LlmUsageRecord(Base):
    """统一 LLM / Embedding 调用用量账本（跨业务、可关联回归运行等来源）。"""

    __tablename__ = "llm_usage_record"
    __table_args__ = (
        Index("ix_llm_usage_created_at", "created_at"),
        Index("ix_llm_usage_purpose_created", "purpose", "created_at"),
        Index("ix_llm_usage_ref", "ref_type", "ref_id"),
        Index("ix_llm_usage_room", "room_id"),
        Index("ix_llm_usage_model_created", "model", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(
        String(32), default="openai_compatible", nullable=False
    )
    purpose: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    profile_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    ref_type: Mapped[str] = mapped_column(String(48), default="", nullable=False)
    ref_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class StoryChainEvaluation(Base):
    """故事链路测试中台记录：链级质量审查/评测结果，按房间与链版本留存。"""

    __tablename__ = "story_chain_evaluation"
    __table_args__ = (
        Index("ix_story_chain_eval_room_created", "room_id", "created_at"),
        Index("ix_story_chain_eval_chain", "chain_id"),
        Index("ix_story_chain_eval_mode_created", "mode", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    chain_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    parent_chain_id: Mapped[str] = mapped_column(
        String(80), default="", nullable=False
    )
    depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    mode: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    play_mode: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    role_visibility_policy: Mapped[str] = mapped_column(
        String(16), default="", nullable=False
    )
    source: Mapped[str] = mapped_column(String(32), default="runtime", nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    hard_gate_failed_json: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    report_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class SemanticReviewRecord(Base):
    """运行期语义一致性审核记录：只存状态/问题码/延迟，不存叙事原文。"""

    __tablename__ = "semantic_review_record"
    __table_args__ = (
        Index("ix_semantic_review_room_created", "room_id", "created_at"),
        Index("ix_semantic_review_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    turn_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    ok: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    issue_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    issue_codes_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    revision_applied: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    error: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class RagRetrievalLog(Base):
    """RAG 检索结构化日志：脱敏查询/哈希/事件 ID，不存候选原文与暗线秘密。"""

    __tablename__ = "rag_retrieval_log"
    __table_args__ = (
        Index("ix_rag_log_room_created", "room_id", "created_at"),
        Index("ix_rag_log_room_turn", "room_id", "turn_id"),
        Index("ix_rag_log_phase_created", "phase", "created_at"),
        Index("ix_rag_log_query_hash", "query_hash"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    turn_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    node_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    chain_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    branch_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    trace_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    phase: Mapped[str] = mapped_column(String(24), default="", nullable=False)
    scope: Mapped[str] = mapped_column(String(16), default="gm", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="ok", nullable=False)
    query: Mapped[str] = mapped_column(String(1000), default="", nullable=False)
    query_normalized: Mapped[str] = mapped_column(
        String(1000), default="", nullable=False
    )
    query_hash: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    is_reference: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    candidate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    injected_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deduped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    used_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    lexical_used_count: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    semantic_used_count: Mapped[int] = mapped_column(
        Integer, default=0, nullable=False
    )
    redacted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    embedding_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class StoryMemorySummary(Base):
    """分层故事记忆摘要（小阶段/大阶段/全局）：版本化保存，支持 LLM 替换与回退。"""

    __tablename__ = "story_memory_summary"
    __table_args__ = (
        Index("ix_story_memory_room_level_stage", "room_id", "level", "stage_id"),
        Index("ix_story_memory_scope", "room_id", "chain_id", "branch_id"),
        Index("ix_story_memory_room_created", "room_id", "created_at"),
        UniqueConstraint(
            "room_id",
            "level",
            "stage_id",
            "chain_id",
            "branch_id",
            "version",
            name="uq_story_memory_stage_version",
        ),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(16), default="small", nullable=False)
    stage_id: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    node_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    act_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    chain_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    branch_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    source: Mapped[str] = mapped_column(
        String(16), default="deterministic", nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    text: Mapped[str] = mapped_column(Text, default="", nullable=False)
    summary_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    evidence_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    source_event_ids_json: Mapped[list] = mapped_column(
        JSON, default=list, nullable=False
    )
    clue_ids_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    turn_id: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    turn_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    turn_to: Mapped[int | None] = mapped_column(Integer, nullable=True)
    redacted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    llm_error: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AgentRun(Base):
    """Agent Runtime 显式状态机运行实例（P1-1）。

    每个行动回合对应一条 run；state_json 保存带 schema/state_version 的
    类型化状态，state_version 用于乐观并发写入，checkpoint_seq 定位最后检查点。
    """

    __tablename__ = "agent_run"
    __table_args__ = (
        UniqueConstraint(
            "room_id", "turn_id", "kind", name="uq_agent_run_room_turn_kind"
        ),
        Index("ix_agent_run_room_status", "room_id", "status"),
        Index("ix_agent_run_status_updated", "status", "updated_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    turn_id: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), default="action", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="running", nullable=False)
    current_node: Mapped[str] = mapped_column(
        String(32), default="load_context", nullable=False
    )
    schema_version: Mapped[str] = mapped_column(
        String(32), default="agent_runtime.v1", nullable=False
    )
    state_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    checkpoint_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, default=120, nullable=False)
    cancel_requested: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False
    )
    lock_owner: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    input_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AgentRunCheckpoint(Base):
    """Agent Runtime 节点检查点：支持重放、重试与中断恢复审计。"""

    __tablename__ = "agent_run_checkpoint"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_agent_run_checkpoint_seq"),
        Index("ix_agent_run_checkpoint_room", "room_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    room_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    turn_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    node: Mapped[str] = mapped_column(String(32), nullable=False)
    event: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    state_version: Mapped[int] = mapped_column(Integer, nullable=False)
    state_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    artifact_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    error_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class LlmBudgetPolicy(Base):
    """LLM token / 成本预算策略（P1-4）：按 scope + 时间窗配置 warn/degrade/reject。"""

    __tablename__ = "llm_budget_policy"
    __table_args__ = (
        UniqueConstraint(
            "scope_type",
            "scope_id",
            "window",
            name="uq_llm_budget_scope_window",
        ),
        Index("ix_llm_budget_enabled", "enabled", "scope_type"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # room_id / profile_id / agent_id / 空字符串（global）的字符串形式。
    scope_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    window: Mapped[str] = mapped_column(String(16), default="hour", nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    enforcement: Mapped[str] = mapped_column(
        String(16), default="warn", nullable=False
    )
    degrade_max_tokens: Mapped[int] = mapped_column(
        Integer, default=256, nullable=False
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LlmBudgetAlert(Base):
    """LLM 预算命中告警（独立表，避免无效回合回滚删除房间事件时丢失告警）。"""

    __tablename__ = "llm_budget_alert"
    __table_args__ = (
        Index("ix_llm_budget_alert_room_created", "room_id", "created_at"),
        Index("ix_llm_budget_alert_trace", "trace_id"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    policy_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    trace_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    turn_id: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    action: Mapped[str] = mapped_column(String(16), default="warn", nullable=False)
    enforcement: Mapped[str] = mapped_column(String(16), default="warn", nullable=False)
    scope_type: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    scope_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    window: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    spent_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    spent_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    max_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    agent: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    phase: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    requested_max_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    effective_max_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class LlmopsDatasetVersion(Base):
    """P2-2 评测数据集版本化：内容摘要可重复、版本递增、激活切换。"""

    __tablename__ = "llmops_dataset_version"
    __table_args__ = (
        UniqueConstraint("dataset_key", "version", name="uq_llmops_dataset_key_version"),
        Index("ix_llmops_dataset_key_status", "dataset_key", "status"),
        Index("ix_llmops_dataset_digest", "digest"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    dataset_key: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    item_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_by: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class LlmopsBaselineVersion(Base):
    """P2-2 评测基线版本化：绑定数据集版本、模型、指标与阈值快照。"""

    __tablename__ = "llmops_baseline_version"
    __table_args__ = (
        UniqueConstraint("baseline_key", "version", name="uq_llmops_baseline_key_version"),
        Index("ix_llmops_baseline_key_status", "baseline_key", "status"),
        Index("ix_llmops_baseline_digest", "digest"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    baseline_key: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    dataset_version_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    provider: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    mock: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    digest: Mapped[str] = mapped_column(String(64), nullable=False)
    source_path: Mapped[str] = mapped_column(String(400), default="", nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    thresholds_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    hard_pass: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    generated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    status: Mapped[str] = mapped_column(String(16), default="candidate", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class LlmopsRubricCalibration(Base):
    """P2-2 rubric evaluator 校准与隔离记录（失败关闭，需人工复核）。"""

    __tablename__ = "llmops_rubric_calibration"
    __table_args__ = (
        Index("ix_llmops_rubric_cal_key_created", "calibration_key", "created_at"),
        Index("ix_llmops_rubric_cal_passed", "passed", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    calibration_key: Mapped[str] = mapped_column(String(120), nullable=False)
    evaluator_model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    generator_model: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    dataset_version_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    sample_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    agreement_rate: Mapped[float | None] = mapped_column(Float, nullable=True)
    mae: Mapped[float | None] = mapped_column(Float, nullable=True)
    winner_agreement: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    isolation_ok: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    blind: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    visible_only: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    report_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sample_ids_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default="pending_review", nullable=False
    )
    reviewer: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    review_note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LlmopsCanaryExperiment(Base):
    """P2-2 在线 canary 实验：稳定分桶、候选流量与自动回滚阈值。"""

    __tablename__ = "llmops_canary_experiment"
    __table_args__ = (
        UniqueConstraint("experiment_id", name="uq_llmops_canary_experiment_id"),
        Index("ix_llmops_canary_status", "status"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    experiment_id: Mapped[str] = mapped_column(String(120), nullable=False)
    baseline_version_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    candidate_version_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    baseline_label: Mapped[str] = mapped_column(
        String(64), default="baseline", nullable=False
    )
    candidate_label: Mapped[str] = mapped_column(
        String(64), default="candidate", nullable=False
    )
    traffic_percent: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    thresholds_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="running", nullable=False)
    rollback_reason: Mapped[str] = mapped_column(
        String(300), default="", nullable=False
    )
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    rolled_back_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    promoted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    stopped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LlmopsCanaryObservation(Base):
    """P2-2 canary 观测样本（按实验+变体聚合用于自动回滚判断）。"""

    __tablename__ = "llmops_canary_observation"
    __table_args__ = (
        Index("ix_llmops_canary_obs_exp_variant", "experiment_id", "variant"),
        Index("ix_llmops_canary_obs_created", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    experiment_id: Mapped[str] = mapped_column(String(120), nullable=False)
    variant: Mapped[str] = mapped_column(String(64), nullable=False)
    unit_id: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    hard_failed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    metrics_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class LlmopsEvalJob(Base):
    """P2-2 持久化评测任务：额度不足排队等待，恢复后继续执行。"""

    __tablename__ = "llmops_eval_job"
    __table_args__ = (
        Index("ix_llmops_eval_job_status_avail", "status", "available_at", "priority"),
        Index("ix_llmops_eval_job_kind_status", "kind", "status"),
        UniqueConstraint("idempotency_key", name="uq_llmops_eval_job_idempotency"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="queued", nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    priority: Mapped[int] = mapped_column(Integer, default=100, nullable=False)
    quota_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    quota_cost_usd: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    quota_reason: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    last_error: Mapped[str] = mapped_column(String(600), default="", nullable=False)
    result_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    available_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    locked_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
    updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class LlmopsThresholdReview(Base):
    """P2-2 基线校准阈值复核记录：应用/保持均留痕，不静默改阈值。"""

    __tablename__ = "llmops_threshold_review"
    __table_args__ = (
        Index("ix_llmops_threshold_review_key_created", "baseline_key", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    baseline_key: Mapped[str] = mapped_column(String(64), default="all", nullable=False)
    calibration_snapshot_json: Mapped[dict] = mapped_column(
        JSON, default=dict, nullable=False
    )
    changes_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    decision: Mapped[str] = mapped_column(String(24), default="kept", nullable=False)
    note: Mapped[str] = mapped_column(String(300), default="", nullable=False)
    reviewer: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
