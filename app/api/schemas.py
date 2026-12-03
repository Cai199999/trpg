from typing import Any, Literal

from pydantic import BaseModel, Field


class ActionRequest(BaseModel):
    text: str = Field(
        min_length=1, max_length=2000, description="玩家行动、聊天或向 NPC 提问"
    )


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    avatar_url: str | None = Field(default=None, max_length=255)
    preferences: dict[str, Any] | None = None


class ActiveProfileRequest(BaseModel):
    profile_id: int = Field(gt=0)


class RoomCharacterSpec(BaseModel):
    source: Literal["pregen", "library", "inline"] = "pregen"
    id: str | None = Field(default=None, max_length=64)
    character_id: int | None = Field(default=None, gt=0)
    sheet: dict[str, Any] | None = None


class RoomCreateRequest(BaseModel):
    profile_id: int = Field(gt=0)
    ruleset_id: str = Field(min_length=1, max_length=32)
    ruleset_version: str | None = Field(default=None, max_length=16)
    content_pack_id: str = Field(min_length=1, max_length=64)
    content_pack_version: str | None = Field(default=None, max_length=32)
    module_id: str = Field(min_length=1, max_length=64)
    difficulty: str = Field(default="standard", max_length=16)
    dm_mode: bool = False
    title: str | None = Field(default=None, max_length=80)
    character: RoomCharacterSpec | None = None
