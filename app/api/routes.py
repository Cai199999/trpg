from dataclasses import asdict

from fastapi import APIRouter, Query

from app.api.schemas import ActionRequest
from app.application.game_service import GameService

router = APIRouter(prefix="/api/v1", tags=["game"])
service = GameService()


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
