from pydantic import BaseModel, Field


class ActionRequest(BaseModel):
    text: str = Field(
        min_length=1, max_length=2000, description="玩家行动、聊天或向 NPC 提问"
    )
