"""WebSocket：按 last_seq 补发玩家可见事件，并持续推送新事件。

P0 采用 1 秒轮询数据库的实现，先打通重连与新事件推送；
后续可替换为进程内事件总线/Redis。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from app.application.auth_service import verify_token
from app.application.game_service import GameService
from app.domain.auth_context import current_user_id as current_user_ctx
from app.domain.errors import GameError

router = APIRouter()
service = GameService()


def _fetch_visible_events(
    room_id: int, after_seq: int, profile_id: int | None
) -> list[dict]:
    return service.get_visible_events(
        room_id, after_seq=after_seq, profile_id=profile_id
    )


@router.websocket("/ws/rooms/{room_id}")
async def room_websocket(websocket: WebSocket, room_id: int) -> None:
    await websocket.accept()
    query = websocket.query_params
    last_seq = int(query.get("last_seq", "0") or 0)
    profile_raw = query.get("profile_id")
    profile_id = int(profile_raw) if profile_raw else None
    token_raw = query.get("token")
    context_token = None
    if token_raw:
        user_id = verify_token(token_raw)
        if user_id is None:
            await websocket.send_json(
                {
                    "type": "error",
                    "code": "AUTH_INVALID",
                    "message": "登录已失效，请重新登录",
                }
            )
            await websocket.close()
            return
        context_token = current_user_ctx.set(user_id)

    try:
        while True:
            try:
                events = await run_in_threadpool(
                    _fetch_visible_events, room_id, last_seq, profile_id
                )
            except GameError as exc:
                await websocket.send_json(
                    {
                        "type": "error",
                        "code": exc.code,
                        "message": exc.message,
                    }
                )
                break
            for event in events:
                last_seq = max(last_seq, event["seq"])
                await websocket.send_json({"kind": "event", **event})
            await asyncio.sleep(1)
    except WebSocketDisconnect:
        return
    finally:
        if context_token is not None:
            current_user_ctx.reset(context_token)
