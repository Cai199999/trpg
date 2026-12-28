import json
import queue
import threading
from dataclasses import asdict

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.api.deps import profile_header
from app.api.schemas import (
    A2AFeedbackRequest,
    ActionRequest,
    AgentMessageFeedbackRequest,
    ActiveProfileRequest,
    AICharacterRequest,
    AIChatRequest,
    AddAIMemberRequest,
    AnswerQuestionRequest,
    AuthLoginRequest,
    AuthRegisterRequest,
    CharacterChatRequest,
    CharacterFavoriteRequest,
    GMMessageRequest,
    NarrationSwipeRequest,
    GMApprovalRequest,
    CharacterCreateRequest,
    CharacterImportRequest,
    CharacterUpdateRequest,
    GMAssistRequest,
    GMAssistSendRequest,
    FeedbackRequest,
    JoinRoomRequest,
    LobbyMatchRequest,
    MemberDecisionRequest,
    ProfileUpdate,
    PublishRoomRequest,
    ReadyRequest,
    ReconnectRequest,
    RetainCharacterRequest,
    RoomCharacterCreateRequest,
    RoomCharacterRecommendationRequest,
    AIMemberRegenerateRequest,
    RoomChatRequest,
    RoomCreateRequest,
    RoomSettingsRequest,
    SecretReplyRequest,
    StoryChatRequest,
    SetRoomCharacterRequest,
    PrepCharacterGenerateRequest,
    PrepCharacterSelectRequest,
    ShareSecretRequest,
    StoryInjectionRequest,
    WarehouseDepositRequest,
    WarehouseWithdrawRequest,
    BlueprintStageUpdateRequest,
    BlueprintStageDecisionRequest,
    BlueprintApproveRequest,
    LongformStartRequest,
    LongformStageRecordRequest,
    LongformStageDecisionRequest,
    NarrativeEvaluationRequest,
    NarrativeExperienceCreateRequest,
    NarrativeExperienceRolloutRequest,
    NarrativeExperienceAttributionRequest,
    NarrativeExperienceStatusRequest,
    NarrativeHoldoutRotateRequest,
    NarrativeJobRequest,
    NarrativePlaytestRunRequest,
    NarrativeRegressionRequest,
    NarrativeRegressionRunRequest,
    NarrativeRegressionSuiteRequest,
    NarrativeRewriteRequest,
    NarrativeRevisionRequest,
)
from app.application.auth_service import AuthService
from app.application.catalog_service import CatalogService
from app.application.character_agent_service import CharacterAgentService
from app.application.character_service import CharacterService
from app.application.game_service import GameService
from app.application.lobby_service import LobbyService
from app.application.map_service import MapService
from app.application.narrative_experience_service import NarrativeExperienceService
from app.application.narrative_job_service import NarrativeQualityJobService
from app.application.narrative_playtest_service import NarrativePlaytestService
from app.application.narrative_regression_service import NarrativeRegressionService
from app.application.other_eval_platform import OtherEvaluationPlatform
from app.application.narrative_platform import NarrativeQualityPlatformService
from app.application.mode_agent import MODE_AGENT_CONFIGS
from app.application.mode_config import MODE_CONFIG
from app.application.prep_character_service import PrepCharacterService
from app.application.profile_service import ProfileService
from app.application.room_service import RoomCreateSpec, RoomService
from app.application.warehouse_service import WarehouseService
from app.config import settings
from app.domain.auth_context import current_user_id
from app.domain.errors import GameError
from app.infrastructure.content.loader import ContentPackLoader

router = APIRouter(prefix="/api/v1", tags=["game"])
service = GameService()
profile_service = ProfileService()
catalog_service = CatalogService()
room_service = RoomService()
lobby_service = LobbyService()
map_service = MapService()
character_service = CharacterService()
character_agent_service = CharacterAgentService(character_service)
content_loader = ContentPackLoader()
auth_service = AuthService()
warehouse_service = WarehouseService()
prep_character_service = PrepCharacterService()
narrative_platform = NarrativeQualityPlatformService()
narrative_job_service = NarrativeQualityJobService(platform=narrative_platform)
narrative_experience_service = NarrativeExperienceService()
narrative_regression_service = NarrativeRegressionService()
narrative_playtest_service = NarrativePlaytestService()
other_eval_platform = OtherEvaluationPlatform()


def require_auth() -> None:
    if current_user_id.get() is None:
        raise GameError("AUTH_REQUIRED", "请先登录", 401)


def _deployment_mode() -> str:
    return (settings.app_mode or "").strip().lower()


def _deployment_ruleset_id() -> str:
    mode = _deployment_mode()
    return str((MODE_CONFIG.get(mode) or {}).get("ruleset_id") or "")


@router.post("/auth/register")
def auth_register(payload: AuthRegisterRequest) -> dict:
    return auth_service.register(payload.email, payload.password, payload.display_name)


@router.post("/auth/login")
def auth_login(payload: AuthLoginRequest) -> dict:
    return auth_service.login(payload.email, payload.password)


@router.get("/auth/me", dependencies=[Depends(require_auth)])
def auth_me() -> dict:
    return auth_service.me()


@router.post("/demo/sessions")
def create_demo_session() -> dict:
    return asdict(service.create_session())


@router.post("/sessions/{session_id}/start")
def start_session(session_id: int) -> dict:
    return asdict(service.start(session_id))


@router.post("/sessions/{session_id}/actions")
def submit_action(session_id: int, payload: ActionRequest) -> dict:
    return asdict(service.act(session_id, payload.text))


@router.get("/sessions/{session_id}")
def get_session(session_id: int) -> dict:
    return asdict(service.get_session(session_id))


@router.get("/sessions/{session_id}/events")
def get_events(session_id: int) -> list[dict]:
    return service.get_events(session_id)


@router.get("/sessions/{session_id}/recall")
def recall(session_id: int, q: str = Query(..., min_length=1)) -> dict:
    """玩家视角检索过去对话，回答“刚才/之前”。"""
    return service.recall(session_id, q)


# ---- 账号档案：一个账号下 CoC / DnD / 自定义三条独立档案 ----


@router.get("/me")
def get_me(profile_id: int | None = Depends(profile_header)) -> dict:
    return profile_service.me(profile_id)


@router.get("/me/profiles")
def list_profiles() -> dict:
    return {"items": profile_service.list_profiles()}


@router.post("/me/profiles/ensure")
def ensure_profiles() -> dict:
    return {"items": profile_service.ensure_profiles()}


@router.patch("/profiles/{profile_id}")
def update_profile(profile_id: int, payload: ProfileUpdate) -> dict:
    return profile_service.update_profile(
        profile_id,
        display_name=payload.display_name,
        avatar_url=payload.avatar_url,
        preferences=payload.preferences,
    )


@router.post("/me/active-profile")
def set_active_profile(payload: ActiveProfileRequest) -> dict:
    return profile_service.set_active_profile(payload.profile_id)


@router.get("/me/warehouse")
def list_warehouse(
    profile_id: int = Query(..., gt=0),
    q: str = Query(default="", max_length=100),
) -> dict:
    """档案仓库：只返回当前档案的持久道具。"""
    return {"items": warehouse_service.list_items(profile_id, q)}


@router.get("/me/warehouse/history")
def warehouse_history(
    profile_id: int = Query(..., gt=0),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    action: str | None = Query(default=None, max_length=32),
) -> dict:
    return {
        "items": warehouse_service.history(
            profile_id, limit, offset=offset, action=action
        )
    }


@router.delete("/me/warehouse/{warehouse_item_id}")
def delete_warehouse_item(
    warehouse_item_id: int, profile_id: int = Query(..., gt=0)
) -> dict:
    return {
        "item": warehouse_service.delete_item(
            warehouse_item_id, container="warehouse", profile_id=profile_id
        )
    }


@router.delete("/me/backpack/{backpack_item_id}")
def delete_backpack_item(
    backpack_item_id: int, profile_id: int = Query(..., gt=0)
) -> dict:
    return {
        "item": warehouse_service.delete_item(
            backpack_item_id, container="backpack", profile_id=profile_id
        )
    }


@router.get("/me/backpack")
def list_account_backpack(
    profile_id: int = Query(..., gt=0),
    q: str = Query(default="", max_length=100),
) -> dict:
    """档案背包：仓库与房间之间的中间层。"""
    return {"items": warehouse_service.list_backpack(profile_id, q)}


@router.post("/me/warehouse/{warehouse_item_id}/to-backpack")
def move_warehouse_to_backpack(
    warehouse_item_id: int, profile_id: int = Query(..., gt=0)
) -> dict:
    return {"item": warehouse_service.move_to_backpack(warehouse_item_id, profile_id)}


@router.post("/me/backpack/{backpack_item_id}/to-warehouse")
def move_backpack_to_warehouse(
    backpack_item_id: int, profile_id: int = Query(..., gt=0)
) -> dict:
    return {"item": warehouse_service.move_to_warehouse(backpack_item_id, profile_id)}


@router.post("/me/warehouse/{warehouse_item_id}/withdraw")
def withdraw_warehouse_item(
    warehouse_item_id: int, payload: WarehouseWithdrawRequest
) -> dict:
    """仓库道具带入当前房间个人背包。"""
    return warehouse_service.withdraw(
        warehouse_item_id, payload.room_id, payload.profile_id
    )


@router.post("/me/warehouse/deposit")
def deposit_warehouse_item(payload: WarehouseDepositRequest) -> dict:
    """房间个人道具存入仓库。"""
    return warehouse_service.deposit(
        payload.room_id, payload.profile_id, payload.item_id
    )


@router.get("/me/characters")
def list_my_characters(
    profile_id: int = Query(..., gt=0),
    room_id: int | None = Query(default=None, gt=0),
) -> dict:
    return {"items": profile_service.list_characters(profile_id, room_id=room_id)}


@router.get("/me/characters/form")
def get_character_form(profile_id: int = Query(..., gt=0)) -> dict:
    return character_service.get_form(profile_id)


@router.post("/me/characters")
def create_character(payload: CharacterCreateRequest) -> dict:
    return character_service.create_character(
        payload.profile_id, payload.name, payload.sheet, origin=payload.origin
    )


@router.get("/me/characters/{character_id}")
def get_character_detail(character_id: int, profile_id: int = Query(..., gt=0)) -> dict:
    return character_service.get_character_detail(profile_id, character_id)


@router.put("/me/characters/{character_id}")
def update_character(character_id: int, payload: CharacterUpdateRequest) -> dict:
    return character_service.update_character(
        payload.profile_id, character_id, payload.sheet, payload.name
    )


@router.put("/me/characters/{character_id}/favorite")
def favorite_character(character_id: int, payload: CharacterFavoriteRequest) -> dict:
    return character_service.set_favorite(
        payload.profile_id, character_id, payload.favorite
    )


@router.delete("/me/characters/{character_id}")
def delete_character(character_id: int, profile_id: int = Query(..., gt=0)) -> dict:
    return character_service.delete_character(profile_id, character_id)


@router.post("/me/characters/dedupe")
def dedupe_characters(profile_id: int = Query(..., gt=0)) -> dict:
    return character_service.dedupe_characters(profile_id)


@router.post("/me/characters/import")
def import_character(payload: CharacterImportRequest) -> dict:
    return character_service.import_character(payload.profile_id, payload.character)


@router.get("/me/character-agent-traces")
def character_agent_traces(
    profile_id: int = Query(..., gt=0),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict:
    return {"items": character_agent_service.list_traces(profile_id, limit)}


@router.get("/me/character-agent-metrics")
def character_agent_metrics(
    profile_id: int = Query(..., gt=0),
    limit: int = Query(default=100, ge=1, le=200),
) -> dict:
    return character_agent_service.trace_metrics(profile_id, limit)


@router.get("/me/character-agent-metrics/all")
def character_agent_metrics_all(
    limit: int = Query(default=500, ge=1, le=2000),
) -> dict:
    return character_agent_service.trace_metrics_all(limit)


@router.post("/me/characters/chat/stream")
def character_agent_chat_stream(payload: CharacterChatRequest) -> StreamingResponse:
    """角色 Agent 流式对话：先推 reply 文本，再推送最终角色卡。"""
    events = character_agent_service.open_stream(
        payload.profile_id,
        [message.model_dump() for message in payload.messages],
        payload.draft,
        character_id=payload.character_id,
        room_id=payload.room_id,
    )
    return StreamingResponse(
        events,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # 关闭 Nginx 等反向代理的缓冲，保证逐字到达浏览器。
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/me/characters/chat")
def character_agent_chat(payload: CharacterChatRequest) -> dict:
    return character_agent_service.chat(
        payload.profile_id,
        [message.model_dump() for message in payload.messages],
        payload.draft,
        character_id=payload.character_id,
        room_id=payload.room_id,
    )


@router.get("/me/lobby")
def get_lobby(profile_id: int = Query(..., gt=0)) -> dict:
    """档案独立大厅：背景、标签、角色面板、角色库与墓地。"""
    return lobby_service.get_lobby(profile_id)


@router.post("/me/lobby/match")
def match_lobby(payload: LobbyMatchRequest) -> dict:
    """按偏好标签匹配：复用同标签等待房间或创建新房间。"""
    return lobby_service.match(payload.profile_id, payload.tags)


# ---- 规则目录 ----


@router.get("/rulesets")
def list_rulesets() -> dict:
    items = catalog_service.list_rulesets()
    ruleset_id = _deployment_ruleset_id()
    if ruleset_id:
        items = [item for item in items if item["id"] == ruleset_id]
    return {"items": items}


# ---- 内容包目录 ----


@router.get("/content-packs")
def list_content_packs(
    ruleset_id: str | None = Query(default=None),
    ruleset_version: str | None = Query(default=None),
) -> dict:
    items = []
    deployment_ruleset = _deployment_ruleset_id()
    for pack in content_loader.load_all():
        if deployment_ruleset and pack.ruleset_id != deployment_ruleset:
            continue
        if ruleset_id and pack.ruleset_id != ruleset_id:
            continue
        if ruleset_version and ruleset_version not in pack.supported_versions:
            continue
        items.append(
            {
                "id": pack.id,
                "version": pack.version,
                "kind": pack.kind,
                "title": pack.title,
                "description": pack.description,
                "ruleset_id": pack.ruleset_id,
                "supported_versions": list(pack.supported_versions),
                "license": pack.license,
                "modules": [module.summary for module in pack.modules.values()],
            }
        )
    return {"items": items}


@router.get("/content-packs/{pack_id}/{pack_version}/modules/{module_id}")
def get_module_summary(pack_id: str, pack_version: str, module_id: str) -> dict:
    pack = content_loader.get(pack_id, pack_version)
    deployment_ruleset = _deployment_ruleset_id()
    if deployment_ruleset and pack.ruleset_id != deployment_ruleset:
        raise GameError(
            "MODE_DEPLOYMENT_MISMATCH",
            f"当前进程只服务 {deployment_ruleset}",
            404,
        )
    if module_id not in pack.modules:
        raise GameError(
            "MODULE_NOT_FOUND", f"内容包 {pack.id} 不存在模组：{module_id}", 404
        )
    return pack.modules[module_id].summary


# ---- 建房 ----


@router.post("/rooms")
def create_room(payload: RoomCreateRequest) -> dict:
    character = (
        payload.character.model_dump(exclude_none=True)
        if payload.character is not None
        else None
    )
    room_id = room_service.create_room(
        RoomCreateSpec(
            profile_id=payload.profile_id,
            ruleset_id=payload.ruleset_id,
            ruleset_version=payload.ruleset_version,
            content_pack_id=payload.content_pack_id,
            content_pack_version=payload.content_pack_version,
            module_id=payload.module_id,
            difficulty=payload.difficulty,
            dm_mode=payload.dm_mode,
            title=payload.title,
            adventure=payload.adventure or "",
            character=character,
            tags=payload.tags,
            story_source=payload.story_source,
            play_mode=payload.play_mode,
            time_target_min=payload.time_target_min,
            story_pipeline_llm=payload.story_pipeline_llm,
            visibility=payload.visibility,
            allow_late_join=payload.allow_late_join,
            allow_custom_character=payload.allow_custom_character,
        )
    )
    return asdict(service.get_session(room_id))


@router.post("/rooms/{room_id}/join")
def join_room(room_id: int, payload: JoinRoomRequest) -> dict:
    room_service.join_room(
        room_id,
        payload.profile_id,
        (
            payload.character.model_dump(exclude_none=True)
            if payload.character is not None
            else None
        ),
    )
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.post("/rooms/{room_id}/ready")
def ready_room(room_id: int, payload: ReadyRequest) -> dict:
    room_service.set_ready(room_id, payload.profile_id, payload.ready)
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.post("/rooms/{room_id}/answers")
def answer_question(room_id: int, payload: AnswerQuestionRequest) -> dict:
    return asdict(
        service.answer_question(
            room_id,
            payload.profile_id,
            payload.question_id,
            payload.answer,
            input_type=payload.input_type,
            selected_index=payload.selected_index,
            client_elapsed_ms=payload.client_elapsed_ms,
            edit_count=payload.edit_count,
        )
    )


@router.post("/rooms/{room_id}/secret-threads/{thread_id}/reply")
def reply_secret_thread(
    room_id: int, thread_id: str, payload: SecretReplyRequest
) -> dict:
    return asdict(
        service.reply_secret_thread(
            room_id, payload.profile_id, thread_id, payload.answer
        )
    )


@router.post("/rooms/{room_id}/gm-messages")
def send_gm_message(room_id: int, payload: GMMessageRequest) -> dict:
    """真人 GM 向指定玩家发送密语。"""
    return asdict(
        service.send_gm_message(
            room_id,
            payload.profile_id,
            payload.target_profile_id,
            payload.text,
        )
    )


@router.get("/rooms/{room_id}/agent-trace")
def get_agent_trace(
    room_id: int,
    profile_id: int = Query(..., gt=0),
    ruleset_mode: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    turn_id: str | None = Query(default=None),
    include_interactions: bool = Query(default=True),
) -> dict:
    return {
        "items": service.get_agent_trace(
            room_id,
            profile_id,
            ruleset_mode=ruleset_mode,
            event_type=event_type,
            turn_id=turn_id,
            include_interactions=include_interactions,
        )
    }


@router.get("/rooms/{room_id}/items")
def get_items(
    room_id: int,
    profile_id: int = Query(..., gt=0),
    all_players: bool = Query(default=False),
) -> dict:
    """玩家视角背包；房主可 all_players=true 查看全队。"""
    return service.items_payload(room_id, profile_id, all_players=all_players)


@router.post("/rooms/{room_id}/items/{item_id}/use")
def use_item(
    room_id: int,
    item_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """使用个人或公共道具；扣次数并应用效果。"""
    return service.use_item(room_id, profile_id, item_id)


@router.post("/rooms/{room_id}/items/{item_id}/share")
def share_item(
    room_id: int,
    item_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """公开个人道具：同一件道具从个人标签改为公共标签。"""
    return service.share_item(room_id, profile_id, item_id)


@router.post("/rooms/{room_id}/items/{item_id}/discard")
def discard_item(
    room_id: int,
    item_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """丢弃个人道具；不可撤销。"""
    return service.discard_item(room_id, profile_id, item_id)


@router.get("/rooms/{room_id}/a2a-metrics")
def get_a2a_metrics(
    room_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """A2A 只读指标：成功率、重试率、延迟与 token。"""
    return service.get_a2a_metrics(room_id, profile_id)


@router.post("/rooms/{room_id}/a2a-feedback")
def post_a2a_feedback(
    room_id: int,
    payload: A2AFeedbackRequest,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """记录 A2A 反馈；只写事件，不直接改状态。"""
    return service.record_a2a_feedback(room_id, profile_id, payload.model_dump())


@router.get("/rooms/{room_id}/gm-channels")
def get_gm_channels(room_id: int, profile_id: int = Query(..., gt=0)) -> dict:
    """真人 GM 视图：所有玩家密语与 AI 辅助提示。"""
    return {"items": service.list_gm_channels(room_id, profile_id)}


@router.post("/rooms/{room_id}/share-secret")
def share_secret(room_id: int, payload: ShareSecretRequest) -> dict:
    """玩家主动同意把暗线公开到全桌频道。"""
    return asdict(service.share_secret(room_id, payload.profile_id))


@router.put("/rooms/{room_id}/character")
def set_room_character(room_id: int, payload: SetRoomCharacterRequest) -> dict:
    room_service.set_room_character(
        room_id,
        payload.profile_id,
        (
            payload.character.model_dump(exclude_none=True)
            if payload.character is not None
            else None
        ),
    )
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.put("/rooms/{room_id}/story-injection")
def set_story_injection(room_id: int, payload: StoryInjectionRequest) -> dict:
    """人类 KP 设置全房间角色背景/暗线的注入策略（优先级高于玩法模式默认）。"""
    room_service.set_story_injection(
        room_id, payload.profile_id, payload.story_injection
    )
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.post("/rooms/{room_id}/prep-characters/generate")
def generate_prep_character(
    room_id: int, payload: PrepCharacterGenerateRequest
) -> dict:
    """故事筹备 Agent 按需调用角色 Agent 生成候选角色（故事 + 暗线）。"""
    return prep_character_service.generate(
        room_id, payload.profile_id, prompt=payload.prompt
    )


@router.post("/rooms/{room_id}/prep-characters/{prep_character_id}/select")
def select_prep_character(
    room_id: int, prep_character_id: str, payload: PrepCharacterSelectRequest
) -> dict:
    """玩家选用筹备候选角色：创建角色卡并装备到自己座位。"""
    prep_character_service.select(room_id, payload.profile_id, prep_character_id)
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.get("/rooms/{room_id}/character-form")
def get_room_character_form(room_id: int, profile_id: int = Query(..., gt=0)) -> dict:
    """等待区创建角色面板：主 Agent 最低属性要求、点数池与空白基础卡。"""
    return character_service.room_character_form(room_id, profile_id)


@router.post("/rooms/{room_id}/character-recommendation")
def recommend_room_character(
    room_id: int, payload: RoomCharacterRecommendationRequest
) -> dict:
    """饰演模式：角色 Agent 根据故事生成的角色信息推荐角色方向。"""
    return character_agent_service.recommend_for_room(room_id, payload.profile_id)


@router.post("/rooms/{room_id}/characters")
def create_room_character(room_id: int, payload: RoomCharacterCreateRequest) -> dict:
    """等待区唯一保存接口：校验最低属性/点数后创建并装备到座位。"""
    created = character_service.create_room_character(
        room_id, payload.profile_id, payload.sheet
    )
    room_service.set_room_character(
        room_id,
        payload.profile_id,
        {"source": "library", "character_id": created["id"]},
    )
    view = asdict(service.get_session(room_id, profile_id=payload.profile_id))
    view["created_character_id"] = created["id"]
    return view


@router.get("/rooms/{room_id}")
def get_room_view(room_id: int, profile_id: int | None = Query(default=None)) -> dict:
    return asdict(service.get_session(room_id, profile_id=profile_id))


@router.get("/rooms/{room_id}/zones/{zone_id}")
def get_zone_detail(
    room_id: int,
    zone_id: str,
    profile_id: int | None = Query(default=None),
) -> dict:
    return map_service.zone_detail(room_id, zone_id, profile_id=profile_id)


@router.get("/rooms/{room_id}/events")
def room_events(
    room_id: int,
    after_seq: int = Query(default=0, ge=0),
    profile_id: int | None = Query(default=None),
) -> list[dict]:
    return service.get_visible_events(
        room_id, after_seq=after_seq, profile_id=profile_id
    )


@router.post("/rooms/{room_id}/reconnect")
def reconnect_room(room_id: int, payload: ReconnectRequest) -> dict:
    return service.reconnect(room_id, payload.profile_id)


@router.post("/rooms/{room_id}/story-chat")
def story_chat(room_id: int, payload: StoryChatRequest) -> dict:
    return service.story_chat(room_id, payload.profile_id, payload.messages)


@router.get("/rooms/{room_id}/blueprint")
def get_story_blueprint(room_id: int, profile_id: int = Query(..., gt=0)) -> dict:
    return service.blueprint_view(room_id, profile_id)


@router.put("/rooms/{room_id}/blueprint/stages/{stage}")
def update_story_blueprint_stage(
    room_id: int, stage: str, payload: BlueprintStageUpdateRequest
) -> dict:
    return service.update_blueprint_stage(
        room_id,
        payload.profile_id,
        stage,
        payload.content,
        note=payload.note,
    )


@router.post("/rooms/{room_id}/blueprint/stages/{stage}/approve")
def approve_story_blueprint_stage(
    room_id: int, stage: str, payload: BlueprintStageDecisionRequest
) -> dict:
    return service.approve_blueprint_stage(
        room_id, payload.profile_id, stage, note=payload.note
    )


@router.post("/rooms/{room_id}/blueprint/stages/{stage}/reject")
def reject_story_blueprint_stage(
    room_id: int, stage: str, payload: BlueprintStageDecisionRequest
) -> dict:
    return service.reject_blueprint_stage(
        room_id, payload.profile_id, stage, note=payload.note
    )


@router.post("/rooms/{room_id}/blueprint/approve")
def approve_story_blueprint(
    room_id: int, payload: BlueprintApproveRequest
) -> dict:
    return service.approve_blueprint(
        room_id, payload.profile_id, lock=payload.lock
    )


@router.post("/rooms/{room_id}/blueprint/lock")
def lock_story_blueprint(
    room_id: int, payload: BlueprintStageDecisionRequest
) -> dict:
    return service.lock_blueprint(room_id, payload.profile_id)


@router.get("/rooms/{room_id}/longform")
def get_story_longform(room_id: int, profile_id: int = Query(..., gt=0)) -> dict:
    return service.longform_view(room_id, profile_id)


@router.post("/rooms/{room_id}/longform/start")
def start_story_longform(room_id: int, payload: LongformStartRequest) -> dict:
    return service.start_longform(room_id, payload.profile_id, title=payload.title)


@router.put("/rooms/{room_id}/longform/stages/{stage}")
def record_story_longform_stage(
    room_id: int, stage: str, payload: LongformStageRecordRequest
) -> dict:
    return service.record_longform_stage(
        room_id, payload.profile_id, stage, payload.content
    )


@router.post("/rooms/{room_id}/longform/stages/{stage}/approve")
def approve_story_longform_stage(
    room_id: int, stage: str, payload: LongformStageDecisionRequest
) -> dict:
    return service.approve_longform_stage(
        room_id, payload.profile_id, stage, note=payload.note
    )


@router.post("/rooms/{room_id}/longform/stages/{stage}/reject")
def reject_story_longform_stage(
    room_id: int, stage: str, payload: LongformStageDecisionRequest
) -> dict:
    return service.reject_longform_stage(
        room_id, payload.profile_id, stage, note=payload.note
    )


@router.post("/rooms/{room_id}/publish")
def publish_room(room_id: int, payload: PublishRoomRequest) -> dict:
    return asdict(service.publish_gm_room(room_id, payload.profile_id, payload.brief))


@router.post("/rooms/{room_id}/ai-chat")
def ai_chat(room_id: int, payload: AIChatRequest) -> dict:
    return asdict(
        service.ai_chat(room_id, payload.profile_id, payload.member_id, payload.text)
    )


@router.post("/rooms/{room_id}/kp-chat")
def kp_ooc_chat(room_id: int, payload: RoomChatRequest) -> dict:
    """AI KP 只读桌聊：只对话、只读公开信息、不提供工具，对话对所有玩家可见。"""
    return asdict(
        service.kp_ooc_chat(room_id, payload.profile_id, payload.text)
    )


@router.post("/rooms/{room_id}/discussion")
def discussion_chat(room_id: int, payload: RoomChatRequest) -> dict:
    """讨论区对全体发言：记录桌聊并交给 AI 调度 Agent 决定回应。"""
    return asdict(
        service.discussion_chat(room_id, payload.profile_id, payload.text)
    )


@router.post("/rooms/{room_id}/chat")
def room_chat(room_id: int, payload: RoomChatRequest) -> dict:
    return asdict(service.room_chat(room_id, payload.profile_id, payload.text))


@router.post("/rooms/{room_id}/members/{member_id}/approve")
def approve_member(
    room_id: int, member_id: int, payload: MemberDecisionRequest
) -> dict:
    return asdict(
        service.decide_member_character(
            room_id, payload.profile_id, member_id, approve=True
        )
    )


@router.post("/rooms/{room_id}/members/{member_id}/reject")
def reject_member(room_id: int, member_id: int, payload: MemberDecisionRequest) -> dict:
    return asdict(
        service.decide_member_character(
            room_id, payload.profile_id, member_id, approve=False
        )
    )


@router.get("/rooms/{room_id}/members/{member_id}/character")
def get_member_character(
    room_id: int,
    member_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    return service.get_member_character(room_id, profile_id, member_id)


@router.post("/rooms/{room_id}/gm-assist")
def gm_assist(room_id: int, payload: GMAssistRequest) -> dict:
    return service.gm_assist(room_id, payload.profile_id, payload.messages)


@router.post("/rooms/{room_id}/gm-assist/send")
def gm_assist_send(room_id: int, payload: GMAssistSendRequest) -> dict:
    return asdict(
        service.gm_assist_send(
            room_id,
            payload.profile_id,
            payload.text,
            payload.assist_seq,
        )
    )


@router.post("/rooms/{room_id}/start")
def start_room(room_id: int, profile_id: int | None = Query(default=None)) -> dict:
    return asdict(service.start(room_id, profile_id=profile_id))


@router.post("/rooms/{room_id}/pause")
def pause_room(room_id: int, profile_id: int | None = Query(default=None)) -> dict:
    return asdict(service.pause(room_id, profile_id=profile_id))


@router.post("/rooms/{room_id}/resume")
def resume_room(room_id: int, profile_id: int | None = Query(default=None)) -> dict:
    return asdict(service.resume(room_id, profile_id=profile_id))


@router.post("/rooms/{room_id}/end")
def end_room(room_id: int, profile_id: int | None = Query(default=None)) -> dict:
    return asdict(service.end(room_id, profile_id=profile_id))


@router.post("/rooms/{room_id}/cancel")
def cancel_room(room_id: int, profile_id: int | None = Query(default=None)) -> dict:
    return asdict(service.cancel(room_id, profile_id=profile_id))


@router.post("/rooms/{room_id}/retain-character")
def retain_character(room_id: int, payload: RetainCharacterRequest) -> dict:
    """赛后保留角色：写回角色库并标记 retained。"""
    return character_service.retain_from_room(room_id, payload.profile_id)


@router.post("/rooms/{room_id}/ai-members")
def add_ai_member(room_id: int, payload: AddAIMemberRequest) -> dict:
    """房主在准备环节添加 AI 玩家（先创建座位，后续再接 Agent）。"""
    room_service.add_ai_member(
        room_id,
        payload.profile_id,
        payload.name,
        payload.character,
    )
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.put("/rooms/{room_id}/ai-members/{member_id}/character")
def update_ai_member_character(
    room_id: int,
    member_id: int,
    payload: AICharacterRequest,
) -> dict:
    """房主更换 AI 玩家在当前预设故事里扮演的角色。"""
    room_service.update_ai_member_character(
        room_id,
        payload.profile_id,
        member_id,
        payload.character.model_dump(),
    )
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.post("/rooms/{room_id}/ai-members/{member_id}/regenerate")
def regenerate_ai_member_character(
    room_id: int,
    member_id: int,
    payload: AIMemberRegenerateRequest,
) -> dict:
    """房主对指定 AI 角色选择重新生成当前 AI 角色。"""
    room_service.regenerate_ai_member_character(
        room_id, payload.profile_id, member_id
    )
    return asdict(service.get_session(room_id, profile_id=payload.profile_id))


@router.delete("/rooms/{room_id}/ai-members/{member_id}")
def remove_ai_member(
    room_id: int,
    member_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    room_service.remove_ai_member(room_id, profile_id, member_id)
    return asdict(service.get_session(room_id, profile_id=profile_id))


@router.post("/rooms/{room_id}/actions")
def room_action(
    room_id: int,
    payload: ActionRequest,
    profile_id: int | None = Query(default=None),
) -> dict:
    return asdict(
        service.act(
            room_id,
            payload.text,
            profile_id=profile_id,
            input_type=payload.input_type,
            selected_option=payload.selected_option,
            selected_index=payload.selected_index,
            client_elapsed_ms=payload.client_elapsed_ms,
            edit_count=payload.edit_count,
            visibility=payload.visibility,
            scene_id=payload.scene_id,
            choice=payload.choice,
        )
    )


@router.post("/rooms/{room_id}/actions/stream")
def room_action_stream(
    room_id: int,
    payload: ActionRequest,
    profile_id: int | None = Query(default=None),
) -> StreamingResponse:
    """SSE 流式行动：先推送 narration 增量，再推送最终 session 视图。"""

    def _sse(event: str, data: dict) -> str:
        return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

    def _events():
        events: queue.Queue = queue.Queue()

        def _worker() -> None:
            try:
                view = service.act(
                    room_id,
                    payload.text,
                    profile_id=profile_id,
                    input_type=payload.input_type,
                    selected_option=payload.selected_option,
                    selected_index=payload.selected_index,
                    client_elapsed_ms=payload.client_elapsed_ms,
                    edit_count=payload.edit_count,
                    visibility=payload.visibility,
                    scene_id=payload.scene_id,
                    on_delta=lambda text: events.put(("delta", {"text": text})),
                    choice=payload.choice,
                )
                events.put(("done", {"view": asdict(view)}))
            except GameError as exc:
                events.put(
                    ("error", {"error": {"code": exc.code, "message": exc.message}})
                )
            except Exception as exc:  # pragma: no cover - defensive stream guard
                events.put(
                    (
                        "error",
                        {"error": {"code": "INTERNAL_ERROR", "message": str(exc)}},
                    )
                )

        threading.Thread(target=_worker, name="room-action-stream", daemon=True).start()
        while True:
            kind, data = events.get()
            yield _sse(kind, data)
            if kind in {"done", "error"}:
                break

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/rooms/{room_id}/ai-actions")
def ai_player_action(
    room_id: int,
    profile_id: int = Query(..., gt=0),
    member_id: int | None = Query(default=None, gt=0),
) -> dict:
    """房主让一个 AI 玩家基于当前公开场景行动一次。"""
    return service.ai_player_action(room_id, profile_id, member_id=member_id)


@router.get("/rooms/{room_id}/scenes")
def list_scenes(
    room_id: int,
    profile_id: int = Query(..., gt=0),
) -> list[dict]:
    """当前活跃的分头场景。"""
    return service.list_scenes(room_id, profile_id)


@router.post("/rooms/{room_id}/scenes/{scene_id}/join")
def join_scene(
    room_id: int,
    scene_id: str,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """加入一个分头场景。"""
    return asdict(service.join_scene(room_id, profile_id, scene_id))


@router.post("/rooms/{room_id}/ai-proposals/{proposal_id}/accept")
def accept_ai_proposal(
    room_id: int,
    proposal_id: str,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """房主采纳 AI 提议并执行。"""
    return asdict(service.accept_ai_proposal(room_id, profile_id, proposal_id))


@router.post("/rooms/{room_id}/ai-proposals/{proposal_id}/reject")
def reject_ai_proposal(
    room_id: int,
    proposal_id: str,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """房主跳过 AI 提议并推进回合。"""
    return asdict(service.reject_ai_proposal(room_id, profile_id, proposal_id))


@router.post("/rooms/{room_id}/narrations/swipe")
def swipe_last_narration(
    room_id: int,
    payload: NarrationSwipeRequest,
) -> dict:
    return asdict(
        service.swipe_last_narration(
            room_id, payload.profile_id, instruction=payload.instruction or ""
        )
    )


@router.get("/rooms/{room_id}/gm-approvals")
def list_gm_approvals(
    room_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    return {"items": service.list_gm_approvals(room_id, profile_id)}


@router.post("/rooms/{room_id}/gm-approvals/{approval_id}/approve")
def approve_gm_approval(
    room_id: int,
    approval_id: str,
    payload: GMApprovalRequest,
) -> dict:
    return asdict(
        service.approve_gm_approval(
            room_id, payload.profile_id, approval_id, text=payload.text
        )
    )


@router.post("/rooms/{room_id}/gm-approvals/{approval_id}/reject")
def reject_gm_approval(
    room_id: int,
    approval_id: str,
    payload: GMApprovalRequest,
) -> dict:
    return asdict(
        service.reject_gm_approval(
            room_id, payload.profile_id, approval_id, reason=payload.reason or ""
        )
    )


@router.post("/rooms/{room_id}/checkpoints")
def create_checkpoint(
    room_id: int,
    profile_id: int = Query(..., gt=0),
    label: str = Query(default=""),
) -> dict:
    return service.create_checkpoint(room_id, profile_id, label)


@router.get("/rooms/{room_id}/checkpoints")
def list_checkpoints(
    room_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    return {"items": service.list_checkpoints(room_id, profile_id)}


@router.post("/rooms/{room_id}/checkpoints/{checkpoint_id}/restore")
def restore_checkpoint(
    room_id: int,
    checkpoint_id: str,
    profile_id: int = Query(..., gt=0),
) -> dict:
    return asdict(service.restore_checkpoint(room_id, profile_id, checkpoint_id))


@router.get("/rooms/{room_id}/settings")
def get_room_settings(
    room_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    return service.room_settings(room_id, profile_id)


@router.put("/rooms/{room_id}/settings")
def update_room_settings(
    room_id: int,
    payload: RoomSettingsRequest,
) -> dict:
    values = payload.model_dump(exclude_none=True)
    values.pop("profile_id", None)
    return service.update_room_settings(room_id, payload.profile_id, values)


@router.post("/rooms/{room_id}/rejoin")
def rejoin_party(
    room_id: int,
    profile_id: int = Query(..., gt=0),
) -> dict:
    """结束单独行动，回到队伍共享场景。"""
    return asdict(service.rejoin_party(room_id, profile_id))


@router.post("/rooms/{room_id}/feedback")
def submit_feedback(room_id: int, payload: FeedbackRequest) -> dict:
    """赛后反馈：整体/分维度 1–5 分；不写入公开事件。"""
    return service.submit_feedback(
        room_id,
        payload.profile_id,
        payload.target_type,
        payload.target_id,
        payload.dimension,
        payload.score,
        payload.comment,
    )


@router.get("/feedback/agent-message/reasons")
def agent_message_feedback_reasons(rating: str | None = Query(default=None)) -> dict:
    """返回单条 Agent 反馈可选的原因标签，供前端动态渲染。"""
    from app.domain.agent_feedback import list_agent_feedback_reasons

    return {"items": list_agent_feedback_reasons(rating)}


@router.post("/feedback/agent-message")
def submit_agent_message_feedback(payload: AgentMessageFeedbackRequest) -> dict:
    """单条 Agent 输出反馈（赞/踩）；默认归因 host_agent，兼容 kp_agent 别名。"""
    return service.submit_agent_message_feedback(
        profile_id=payload.profile_id,
        room_id=payload.room_id,
        agent_type=payload.agent_type,
        message_id=payload.message_id,
        rating=payload.rating,
        comment=payload.comment,
        reason_tags=payload.reason_tags,
    )


@router.get("/rooms/{room_id}/analytics")
def room_analytics(
    room_id: int,
    profile_id: int | None = Query(default=None),
) -> dict:
    """房主查看本局交互埋点与反馈聚合；不含玩家原文与暗线内容。"""
    return service.analytics_summary(room_id, profile_id)


@router.get("/rooms/{room_id}/snapshots")
def room_snapshots(
    room_id: int,
    profile_id: int | None = Query(default=None),
    turn_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """房主查看单回合调试快照；只读归档，不改变对局。"""
    return {
        "items": service.list_turn_snapshots(
            room_id, profile_id, turn_id=turn_id, limit=limit
        )
    }


@router.get("/rooms/{room_id}/feedback")
def room_feedback(
    room_id: int,
    profile_id: int | None = Query(default=None),
) -> dict:
    """房主查看赛后反馈明细。"""
    return {"items": service.list_feedback(room_id, profile_id)}


@router.get("/rooms/{room_id}/intent-metrics")
def room_intent_metrics(
    room_id: int,
    profile_id: int | None = Query(default=None),
    limit: int = Query(default=200, ge=1, le=500),
) -> dict:
    """房主只读：每类意图的调用频率、token 与工具失败。"""
    report = service.diagnose_room(room_id, profile_id, limit=limit)
    metrics = report.get("metrics") or {}
    return {
        "room_id": room_id,
        "snapshot_count": report.get("snapshot_count", 0),
        "unclassified_rate": metrics.get("unclassified_rate", 0.0),
        "intent_stats": metrics.get("intent_stats", {}),
    }


@router.get("/rooms/{room_id}/diagnosis")
def room_diagnosis(
    room_id: int,
    profile_id: int | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    """房主只读诊断：路由/引导/RAG/一致性/图结构结论；不改变对局。"""
    return service.diagnose_room(room_id, profile_id, limit=limit)


@router.get("/platform/layers")
def platform_layers() -> dict:
    """全平台层次注册表 + 自检问题；供集成检查与调试页读取。"""
    from app.application.platform_layers import registry_payload, validate_registry

    payload = registry_payload()
    payload["validation_issues"] = validate_registry()
    return payload


@router.get("/agents")
def list_agents() -> dict:
    """全平台智能体登记表：入口、模型、输出预算、调试端点与状态。"""
    from app.application.agent_registry import registry_payload, validate_registry

    payload = registry_payload()
    payload["validation_issues"] = validate_registry()
    return payload


@router.get("/mode-agents")
def list_mode_agents() -> dict:
    """三个相似游戏的显式 Agent 配置，含默认规则引擎的工具目录。"""
    from app.rulesets.factory import default_registry

    registry = default_registry()
    items = []
    for config in MODE_AGENT_CONFIGS.values():
        ruleset = None
        pack = None
        try:
            version = catalog_service.get_default_version(config.ruleset_id)["version"]
            ruleset = registry.resolve(config.ruleset_id, version)
            if config.content_pack_hint:
                pack = content_loader.get(config.content_pack_hint)
        except GameError:
            # 目录尚未初始化时仍返回基本配置，不让调试接口 500。
            pass
        items.append(config.describe(ruleset, pack))
    return {"items": items}


@router.get("/rooms/{room_id}/agent-config")
def room_agent_config(
    room_id: int,
    profile_id: int | None = Query(default=None),
) -> dict:
    """房间级 Agent 配置：prompt、规则版本、内容包和规则引擎工具目录。"""
    return service.agent_config(room_id, profile_id)


# ==================== 叙事质量中台 ====================


@router.get("/quality-platform/subplatforms")
def quality_platform_subplatforms() -> dict:
    """叙事质量中台注册表：评测/数据子中台与后续扩展入口。"""
    return narrative_platform.subplatforms()


@router.get("/quality-platform/summary")
def quality_platform_summary() -> dict:
    """数据子中台总览：制品/评测/脱敏经验、回归与试玩统计。"""
    payload = narrative_platform.summary()
    payload["narrative_playtests"] = narrative_playtest_service.summary()
    return payload


@router.get("/quality-platform/llm-usage")
def quality_platform_llm_usage(
    ref_type: str = Query(default="", max_length=48),
    ref_id: str = Query(default="", max_length=80),
    purpose: str = Query(default="", max_length=80),
    limit: int = Query(default=50, ge=1, le=500),
) -> dict:
    """统一 LLM 用量账本：按来源（如回归运行）或用途汇总 token 与估算成本。"""
    from app.application.llm_usage_service import (
        list_llm_usage_records,
        summarize_llm_usage,
    )

    return {
        "summary": summarize_llm_usage(
            ref_type=ref_type, ref_id=ref_id, purpose=purpose
        ),
        "records": list_llm_usage_records(
            ref_type=ref_type, ref_id=ref_id, purpose=purpose, limit=limit
        ),
    }


@router.post("/quality-platform/branch-evaluations")
def quality_platform_branch_evaluate(payload: dict) -> dict:
    """动态分支 Agent 评测：确定性硬门槛 + 可选 LLM rubric（payload.use_llm）。"""
    from app.application.branch_eval_platform import evaluate_branch_bundle

    body = dict(payload or {})
    use_llm = body.pop("use_llm", None)
    return evaluate_branch_bundle(body, use_llm=use_llm)


@router.post("/quality-platform/evaluations")
def quality_platform_evaluate(payload: NarrativeEvaluationRequest) -> dict:
    """接收完整故事 .md，在独立评测上下文中产出修改简报与脱敏经验。"""
    return narrative_platform.evaluate_markdown(
        payload.markdown,
        title=payload.title,
        source=payload.source,
        metadata=payload.metadata,
        previous_evaluation_id=payload.previous_evaluation_id,
        use_llm=payload.use_llm,
    )


@router.get("/quality-platform/evaluations")
def quality_platform_evaluations(
    artifact_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return narrative_platform.list_evaluations(artifact_id=artifact_id, limit=limit)


@router.get("/quality-platform/evaluations/{evaluation_id}")
def quality_platform_evaluation_detail(evaluation_id: int) -> dict:
    return narrative_platform.get_evaluation(evaluation_id)


@router.post("/quality-platform/evaluations/{evaluation_id}/revisions")
def quality_platform_revision(
    evaluation_id: int, payload: NarrativeRevisionRequest
) -> dict:
    """提交改写后的 .md，创建新制品与复评记录并保留 lineage。"""
    return narrative_platform.revise_evaluation(
        evaluation_id,
        payload.markdown,
        title=payload.title,
        metadata=payload.metadata,
        use_llm=payload.use_llm,
    )


@router.post("/quality-platform/evaluations/{evaluation_id}/rewrite")
def quality_platform_rewrite(
    evaluation_id: int, payload: NarrativeRewriteRequest
) -> dict:
    """按修改简报自动改写完整故事，并自动创建修订制品与复评记录。"""
    return narrative_platform.rewrite_evaluation(
        evaluation_id,
        use_llm=payload.use_llm,
        evaluation_use_llm=payload.evaluate_use_llm,
    )


@router.get("/quality-platform/evaluations/{evaluation_id}/diff")
def quality_platform_evaluation_diff(
    evaluation_id: int,
    against: int | None = Query(default=None, gt=0),
) -> dict:
    """比较两轮评测：分数/维度、问题增减与章节变化。"""
    return narrative_platform.evaluation_diff(evaluation_id, against)


@router.get("/quality-platform/experiences/active-context")
def quality_platform_active_experience_context(
    limit: int = Query(default=50, ge=1, le=100),
) -> dict:
    """当前生效（active）的脱敏经验卡如何注入生成提示词。"""
    return narrative_experience_service.generation_context(limit=limit)


@router.post("/quality-platform/experiences/rollout")
def quality_platform_experience_rollout(
    payload: NarrativeExperienceRolloutRequest,
) -> dict:
    """回归评估并按 promote/rollback/reject 推进指定经验卡状态机。"""
    return narrative_experience_service.rollout(
        payload.baseline_evaluation_ids,
        payload.candidate_evaluation_ids,
        payload.experience_ids,
        apply=payload.apply,
    )


@router.get("/quality-platform/calibration/export")
def quality_platform_calibration_export(
    limit: int = Query(default=50, ge=1, le=200),
    include_markdown: bool = Query(default=True),
    unique_titles: bool = Query(default=True),
) -> dict:
    """导出人工校准样本（跨故事留出集），含故事原文、模型评分与问题。"""
    return narrative_experience_service.calibration_export(
        limit=limit,
        include_markdown=include_markdown,
        unique_titles=unique_titles,
    )


@router.post("/quality-platform/regressions")
def quality_platform_regression(payload: NarrativeRegressionRequest) -> dict:
    """比较基线与候选评测，给出 promote / reject / rollback 建议。"""
    return narrative_experience_service.regression(
        payload.baseline_evaluation_ids,
        payload.candidate_evaluation_ids,
    )


@router.post("/quality-platform/regression-suites")
def quality_platform_regression_suite(payload: NarrativeRegressionSuiteRequest) -> dict:
    """创建或更新跨故事回归集（regression / holdout 用例）。"""
    return narrative_regression_service.create_or_update_suite(
        name=payload.name,
        description=payload.description,
        cases=[item.model_dump() for item in payload.cases],
    )


@router.get("/quality-platform/regression-suites")
def quality_platform_regression_suites(
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return narrative_regression_service.list_suites(limit=limit)


@router.get("/quality-platform/regression-suites/{suite_id}")
def quality_platform_regression_suite_detail(suite_id: int) -> dict:
    return narrative_regression_service.get_suite(suite_id)


@router.post("/quality-platform/regression-runs")
def quality_platform_regression_run_enqueue(
    payload: NarrativeRegressionRunRequest,
) -> dict:
    """入队一次回归长跑运行：按当前/空经验上下文重新生成并配对评测。"""
    return narrative_regression_service.enqueue_run(
        payload.suite_id,
        baseline_run_id=payload.baseline_run_id,
        experience_mode=payload.experience_mode,
        use_llm=payload.use_llm,
        apply_rollout=payload.apply_rollout,
        experience_ids=payload.experience_ids,
        samples_per_case=payload.samples_per_case,
        include_holdout=payload.include_holdout,
        playtest_turns=payload.playtest_turns,
    )


@router.get("/quality-platform/regression-runs")
def quality_platform_regression_runs(
    suite_id: int | None = Query(default=None, gt=0),
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return narrative_regression_service.list_runs(
        suite_id=suite_id, status=status, limit=limit
    )


@router.get("/quality-platform/regression-runs/{run_id}")
def quality_platform_regression_run_detail(run_id: int) -> dict:
    return narrative_regression_service.get_run(run_id)


@router.post("/quality-platform/regression-runs/{run_id}/execute")
def quality_platform_regression_run_execute(run_id: int) -> dict:
    """同步执行一次 pending 回归运行（真实生成较慢，通常由 worker 执行）。"""
    return narrative_regression_service.execute_run(run_id)


@router.post("/quality-platform/regression-suites/{suite_id}/holdout-rotate")
def quality_platform_holdout_rotate(
    suite_id: int, payload: NarrativeHoldoutRotateRequest
) -> dict:
    """轮换留出集：封存当前 holdout 并替换为新用例。"""
    return narrative_regression_service.rotate_holdout(
        suite_id,
        holdout_cases=[item.model_dump() for item in payload.cases],
        reason=payload.reason,
    )


@router.get("/quality-platform/regression-suites/{suite_id}/holdout-archive")
def quality_platform_holdout_archive(suite_id: int) -> dict:
    return narrative_regression_service.list_holdout_archive(suite_id)


@router.post("/quality-platform/attributions")
def quality_platform_attribute_experiences(
    payload: NarrativeExperienceAttributionRequest,
) -> dict:
    """经验卡单卡 leave-one-out 归因（同步执行，真实模型下耗时较长）。"""
    return narrative_regression_service.attribute_experiences(
        payload.suite_id,
        reference_run_id=payload.reference_run_id,
        experience_ids=payload.experience_ids,
        target_experience_ids=payload.target_experience_ids,
        samples_per_case=payload.samples_per_case,
        use_llm=payload.use_llm,
        max_cards=payload.max_cards,
        prune_threshold=payload.prune_threshold,
        apply_prune=payload.apply_prune,
    )


@router.get("/quality-platform/attributions")
def quality_platform_attributions(
    suite_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    return narrative_regression_service.list_attributions(
        suite_id=suite_id, limit=limit
    )


@router.post("/quality-platform/playtests")
def quality_platform_playtest(payload: NarrativePlaytestRunRequest) -> dict:
    """生成故事并创建真实房间跑逐回合试玩采集。"""
    return narrative_playtest_service.run_for_case(
        {
            "case_id": payload.case_id,
            "title": payload.title,
            "adventure": payload.adventure,
            "tags": payload.tags,
            "duration_min": payload.duration_min,
            "ruleset_id": payload.ruleset_id,
            "ruleset_version": payload.ruleset_version,
            "difficulty": payload.difficulty,
            "play_mode": payload.play_mode,
        },
        turns=payload.turns,
    )


@router.get("/quality-platform/playtests")
def quality_platform_playtests(
    regression_run_id: int | None = Query(default=None, gt=0),
    artifact_id: int | None = Query(default=None, gt=0),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return narrative_playtest_service.list_reports(
        regression_run_id=regression_run_id,
        artifact_id=artifact_id,
        limit=limit,
    )


@router.get("/quality-platform/playtests/{playtest_id}")
def quality_platform_playtest_detail(playtest_id: int) -> dict:
    return narrative_playtest_service.get_report(playtest_id)


@router.get("/quality-platform/other-evaluations")
def quality_platform_other_evaluations() -> dict:
    """其他测评子中台：KP/角色/道具/A2A 等非完整故事类评测汇总。"""
    return other_eval_platform.summary()


@router.get("/quality-platform/trends")
def quality_platform_trends(
    limit: int = Query(default=50, ge=1, le=500),
) -> dict:
    """按时间正序返回最近评测点，供趋势视图。"""
    return narrative_platform.trends(limit=limit)


@router.patch("/quality-platform/experiences/{experience_id}")
def quality_platform_update_experience(
    experience_id: int, payload: NarrativeExperienceStatusRequest
) -> dict:
    """经验卡治理状态流转（candidate / validated / active / retired）。"""
    return narrative_platform.update_experience_status(
        experience_id, payload.status, payload.note
    )


@router.post("/quality-platform/jobs")
def quality_platform_enqueue_job(payload: NarrativeJobRequest) -> dict:
    """提交持久化任务：批量评测（可附带自动改写复评）或改写指定评测。"""
    return narrative_job_service.enqueue(
        payload.kind,
        markdown=payload.markdown,
        title=payload.title,
        source=payload.source,
        metadata=payload.metadata,
        use_llm=payload.use_llm,
        rewrite=payload.rewrite,
        evaluation_id=payload.evaluation_id,
    )


@router.get("/quality-platform/jobs")
def quality_platform_jobs(
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return narrative_job_service.list(status=status, limit=limit)


@router.get("/quality-platform/jobs/{job_id}")
def quality_platform_job_detail(job_id: int) -> dict:
    return narrative_job_service.get(job_id)


@router.get("/quality-platform/artifacts")
def quality_platform_artifacts(
    limit: int = Query(default=50, ge=1, le=200),
) -> dict:
    return narrative_platform.list_artifacts(limit=limit)


@router.get("/quality-platform/artifacts/{artifact_id}")
def quality_platform_artifact_detail(artifact_id: int) -> dict:
    return narrative_platform.get_artifact(artifact_id)


@router.post("/quality-platform/experiences")
def quality_platform_create_experience(
    payload: NarrativeExperienceCreateRequest,
) -> dict:
    """人工沉淀一条脱敏结构经验卡（默认 candidate，按指纹幂等）。"""
    return narrative_platform.create_experience(
        dimension=payload.dimension,
        pattern_key=payload.pattern_key,
        pattern=payload.pattern,
        principle=payload.principle,
        constraint_text=payload.constraint_text,
        check_hint=payload.check_hint,
        status=payload.status,
        source=payload.source,
    )


@router.get("/quality-platform/experiences")
def quality_platform_experiences(
    dimension: str | None = Query(default=None, max_length=48),
    status: str | None = Query(default=None, max_length=24),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict:
    return narrative_platform.list_experiences(
        dimension=dimension, status=status, limit=limit
    )
