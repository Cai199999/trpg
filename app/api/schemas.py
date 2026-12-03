from typing import Any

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
