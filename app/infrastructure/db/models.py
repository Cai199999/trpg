from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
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


class Room(Base):
    __tablename__ = "room"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(8), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(80), nullable=False)
    host_id: Mapped[int] = mapped_column(ForeignKey("user.id"), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="lobby", nullable=False)
    dm_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    difficulty: Mapped[str] = mapped_column(
        String(16), default="standard", nullable=False
    )
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False)
    min_players: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    recommended_players: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    max_players: Mapped[int] = mapped_column(Integer, default=4, nullable=False)
    time_target_min: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    run_sheet_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    state_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    last_event_seq: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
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
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(
        ForeignKey("room.id"), nullable=False, index=True
    )
    user_id: Mapped[int | None] = mapped_column(ForeignKey("user.id"), nullable=True)
    role: Mapped[str] = mapped_column(String(16), default="player", nullable=False)
    is_ai: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    seat_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    ready: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="joined", nullable=False)
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Character(Base):
    __tablename__ = "character"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("user.id"), nullable=False, index=True
    )
    ruleset_id: Mapped[str] = mapped_column(String(32), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    sheet_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class RoomCharacter(Base):
    __tablename__ = "room_character"
    __table_args__ = (
        UniqueConstraint("room_id", "member_id", name="uq_room_character_member"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(
        ForeignKey("room.id"), nullable=False, index=True
    )
    member_id: Mapped[int] = mapped_column(ForeignKey("room_member.id"), nullable=False)
    character_id: Mapped[int | None] = mapped_column(
        ForeignKey("character.id"), nullable=True
    )
    snapshot_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    approval_status: Mapped[str] = mapped_column(
        String(16), default="approved", nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Event(Base):
    __tablename__ = "event"
    __table_args__ = (
        UniqueConstraint("room_id", "seq", name="uq_event_room_seq"),
        Index("ix_event_room_type_seq", "room_id", "type", "seq"),
    )

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(
        ForeignKey("room.id"), nullable=False, index=True
    )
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
    payload_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Scene(Base):
    __tablename__ = "scene"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, autoincrement=True)
    room_id: Mapped[int] = mapped_column(
        ForeignKey("room.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    map_mode: Mapped[str] = mapped_column(String(16), default="zone", nullable=False)
    scene_json: Mapped[dict] = mapped_column(JSON, nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )
