from dataclasses import asdict

from fastapi import APIRouter, Depends, Query

from app.api.deps import profile_header
from app.api.schemas import ActionRequest, ActiveProfileRequest, ProfileUpdate
from app.application.catalog_service import CatalogService
from app.application.game_service import GameService
from app.application.profile_service import ProfileService

router = APIRouter(prefix="/api/v1", tags=["game"])
service = GameService()
profile_service = ProfileService()
catalog_service = CatalogService()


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


@router.get("/me/characters")
def list_my_characters(profile_id: int = Query(..., gt=0)) -> dict:
    return {"items": profile_service.list_characters(profile_id)}


# ---- 规则目录 ----


@router.get("/rulesets")
def list_rulesets() -> dict:
    return {"items": catalog_service.list_rulesets()}
