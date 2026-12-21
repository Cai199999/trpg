from typing import Any, Literal

from pydantic import BaseModel, Field


class AuthRegisterRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=128)
    display_name: str = Field(default="", max_length=64)


class AuthLoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class ActionRequest(BaseModel):
    text: str = Field(
        min_length=1, max_length=2000, description="玩家行动、聊天或向 NPC 提问"
    )
    # 埋点元数据：自由输入 / 选项 / 快捷动作；旧客户端不传时按自由输入处理。
    input_type: Literal["free_text", "option", "quick_action"] = "free_text"
    selected_option: str | None = Field(default=None, max_length=255)
    selected_index: int | None = Field(default=None, ge=0, le=50)
    client_elapsed_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    edit_count: int = Field(default=0, ge=0, le=10_000)
    # 单独行动：行动与叙事只对本人和 GM 可见；默认全队公开。
    visibility: Literal["table", "solo"] = "table"
    # 加入指定的分头场景；不传时创建/继续自己的单独场景。
    scene_id: str | None = Field(default=None, max_length=64)
    # 终局节点的显式选择；__auto__ 表示不自行选择、按默认局势收束。
    choice: str | None = Field(default=None, max_length=64)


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
    # 角色背景/暗线提交方式：default 按角色来源决定；none 不提交；
    # story_agent（兼容旧值）注入对局主持 Agent；kp 提交给人类 KP。
    story_injection: Literal["default", "none", "story_agent", "kp"] | None = None


class RoomCreateRequest(BaseModel):
    profile_id: int = Field(gt=0)
    ruleset_id: str = Field(min_length=1, max_length=32)
    ruleset_version: str | None = Field(default=None, max_length=16)
    content_pack_id: str = Field(min_length=1, max_length=64)
    content_pack_version: str | None = Field(default=None, max_length=32)
    module_id: str | None = Field(default=None, max_length=64)
    difficulty: str = Field(default="standard", max_length=16)
    dm_mode: bool = False
    title: str | None = Field(default=None, max_length=80)
    # 玩家“今天想开始什么冒险”的自由描述；生成故事时优先于标签。
    adventure: str | None = Field(default=None, max_length=1000)
    character: RoomCharacterSpec | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    story_source: Literal["preset", "generated"] = "preset"
    time_target_min: int | None = Field(default=None, ge=10, le=180)
    story_pipeline_llm: bool | None = None
    visibility: Literal["public", "private"] = "public"
    allow_late_join: bool = False
    allow_custom_character: bool = True


class LobbyMatchRequest(BaseModel):
    profile_id: int = Field(gt=0)
    tags: list[str] = Field(default_factory=list, max_length=12)


class JoinRoomRequest(BaseModel):
    profile_id: int = Field(gt=0)
    character: RoomCharacterSpec | None = None


class GMMessageRequest(BaseModel):
    profile_id: int = Field(gt=0, description="发送者，必须是有真人 GM 权限的房主")
    target_profile_id: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)


class ShareSecretRequest(BaseModel):
    profile_id: int = Field(gt=0)


class SecretReplyRequest(BaseModel):
    profile_id: int = Field(gt=0)
    answer: str = Field(min_length=1, max_length=500)


class StoryChatRequest(BaseModel):
    profile_id: int = Field(gt=0)
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=40)


class PublishRoomRequest(BaseModel):
    profile_id: int = Field(gt=0)
    brief: dict[str, Any] | None = None


class BlueprintStageUpdateRequest(BaseModel):
    profile_id: int = Field(gt=0)
    content: dict[str, Any]
    note: str = Field(default="", max_length=500)


class BlueprintStageDecisionRequest(BaseModel):
    profile_id: int = Field(gt=0)
    note: str = Field(default="", max_length=500)


class BlueprintApproveRequest(BaseModel):
    profile_id: int = Field(gt=0)
    lock: bool = False


class LongformStartRequest(BaseModel):
    profile_id: int = Field(gt=0)
    title: str = Field(default="", max_length=120)


class LongformStageRecordRequest(BaseModel):
    profile_id: int = Field(gt=0)
    content: dict[str, Any]


class LongformStageDecisionRequest(BaseModel):
    profile_id: int = Field(gt=0)
    note: str = Field(default="", max_length=500)


class AIChatRequest(BaseModel):
    profile_id: int = Field(gt=0)
    member_id: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)


class RoomChatRequest(BaseModel):
    profile_id: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=500)


class MemberDecisionRequest(BaseModel):
    profile_id: int = Field(gt=0)


class GMAssistRequest(BaseModel):
    profile_id: int = Field(gt=0)
    messages: list[dict[str, Any]] = Field(default_factory=list, max_length=40)


class GMAssistSendRequest(BaseModel):
    profile_id: int = Field(gt=0)
    text: str = Field(min_length=1, max_length=2000)
    # 采纳的 AI 辅助建议事件 seq；不传表示 GM 自己写的旁白。
    assist_seq: int | None = Field(default=None, ge=0)


class AnswerQuestionRequest(BaseModel):
    profile_id: int = Field(gt=0)
    question_id: str = Field(min_length=1, max_length=32)
    answer: str = Field(min_length=1, max_length=500)
    # 点选选项时传 option + 序号；手输时保持 free_text。
    input_type: Literal["free_text", "option"] = "free_text"
    selected_index: int | None = Field(default=None, ge=0, le=50)
    client_elapsed_ms: int | None = Field(default=None, ge=0, le=3_600_000)
    edit_count: int = Field(default=0, ge=0, le=10_000)


class WarehouseWithdrawRequest(BaseModel):
    room_id: int = Field(gt=0)
    profile_id: int = Field(gt=0)


class WarehouseDepositRequest(BaseModel):
    room_id: int = Field(gt=0)
    profile_id: int = Field(gt=0)
    item_id: int = Field(gt=0)


class A2AFeedbackRequest(BaseModel):
    trace_id: str = Field(default="", max_length=128)
    request_id: str = Field(min_length=1, max_length=128)
    from_agent: str = Field(default="", max_length=64)
    to_agent: str = Field(default="", max_length=64)
    task: str = Field(default="", max_length=64)
    verdict: Literal["accept", "revise", "reject"]
    reason_code: str = Field(default="other", max_length=64)
    reason_text: str = Field(default="", max_length=2000)
    suggested_fix: str = Field(default="", max_length=2000)
    source: Literal["caller", "human", "check_model", "system"] = "human"


class FeedbackRequest(BaseModel):
    profile_id: int = Field(gt=0)
    target_type: Literal["room", "node", "check", "message"] = "room"
    target_id: str = Field(default="", max_length=64)
    dimension: Literal[
        "overall",
        "coherence",
        "pacing",
        "npc_consistency",
        "agency",
        "fairness",
        "atmosphere",
        "replay",
        "helpful",
    ] = "overall"
    score: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)


class AgentMessageFeedbackRequest(BaseModel):
    profile_id: int = Field(gt=0)
    room_id: int | None = Field(default=None, gt=0)
    agent_type: Literal[
        "host_agent", "story_agent", "kp_agent", "ai_player_agent", "character_agent"
    ] = "host_agent"
    message_id: str = Field(min_length=1, max_length=128)
    rating: Literal["up", "down"] = "up"
    comment: str = Field(default="", max_length=2000)
    reason_tags: list[str] = Field(default_factory=list, max_length=8)


class RoomSettingsRequest(BaseModel):
    profile_id: int = Field(gt=0)
    ai_auto_proposal: bool | None = None
    gm_approval_enabled: bool | None = None


class NarrationSwipeRequest(BaseModel):
    profile_id: int = Field(gt=0)
    instruction: str | None = Field(default=None, max_length=300)


class GMApprovalRequest(BaseModel):
    profile_id: int = Field(gt=0)
    text: str | None = Field(default=None, max_length=2000)
    reason: str | None = Field(default=None, max_length=200)


class ReadyRequest(BaseModel):
    profile_id: int = Field(gt=0)
    ready: bool = True


class SetRoomCharacterRequest(BaseModel):
    profile_id: int = Field(gt=0)
    character: RoomCharacterSpec | None = None


class StoryInjectionRequest(BaseModel):
    profile_id: int = Field(gt=0)
    story_injection: Literal["none", "story_agent", "kp"]


class ReconnectRequest(BaseModel):
    profile_id: int = Field(gt=0)


class CharacterCreateRequest(BaseModel):
    profile_id: int = Field(gt=0)
    name: str | None = Field(default=None, max_length=64)
    sheet: dict[str, Any]
    # 静默来源：大厅创建 / 房间内创建。
    origin: Literal["lobby", "room"] = "lobby"


class CharacterUpdateRequest(BaseModel):
    profile_id: int = Field(gt=0)
    name: str | None = Field(default=None, max_length=64)
    sheet: dict[str, Any]


class CharacterFavoriteRequest(BaseModel):
    profile_id: int = Field(gt=0)
    favorite: bool = True


class CharacterImportRequest(BaseModel):
    profile_id: int = Field(gt=0)
    character: dict[str, Any]


class CharacterChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"] = "user"
    content: str = Field(min_length=1, max_length=2000)


class CharacterChatRequest(BaseModel):
    profile_id: int = Field(gt=0)
    messages: list[CharacterChatMessage] = Field(default_factory=list, max_length=40)
    draft: dict[str, Any] | None = None
    # 已保存角色进入 Agent 编辑时传入；retained 角色会被拒绝。
    character_id: int | None = Field(default=None, gt=0)
    # 等待区创建角色时传入房间，Agent 会读取本局最低属性与点数池。
    room_id: int | None = Field(default=None, gt=0)


class RoomCharacterCreateRequest(BaseModel):
    profile_id: int = Field(gt=0)
    sheet: dict[str, Any]


class RetainCharacterRequest(BaseModel):
    profile_id: int = Field(gt=0)


class AddAIMemberRequest(BaseModel):
    profile_id: int = Field(gt=0)
    name: str | None = Field(default=None, max_length=32)
    # 可选：房主指定 AI 玩家扮演当前模组的哪张预设角色。
    character: RoomCharacterSpec | None = None


class AICharacterRequest(BaseModel):
    profile_id: int = Field(gt=0)
    character: RoomCharacterSpec
