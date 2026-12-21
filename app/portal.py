"""统一入口：一个账号，三个模式服务。

- Portal 自己持有唯一的账号表（user / user_identity）。
- 三个模式服务各自有独立数据库与进程，通过 HTTP 反代接入。
- 前端只登录一次，用同一个 Bearer token；请求带 `X-Mode` 选择游戏。
- 模式服务只保留同 id 的轻量 user 镜像，账号真源在 portal。
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import websockets
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.api.schemas import AuthLoginRequest, AuthRegisterRequest
from app.application.auth_service import AuthService, issue_token, verify_token
from app.config import (
    resolve_frontend_assets_dir,
    resolve_frontend_index,
    settings,
)
from app.domain.auth_context import current_user_id as current_user_ctx
from app.domain.errors import GameError
from app.infrastructure.db.models import User, UserIdentity
from app.infrastructure.db.repository import GameRepository
from app.infrastructure.db.session import db_session, init_db

MODES = ("coc", "dnd", "custom")


class ActiveModeRequest(BaseModel):
    profile_id: int = Field(gt=0)
    mode: str = Field(min_length=1, max_length=16)


def _default_service_urls() -> dict[str, str]:
    return {
        "coc": settings.coc_service_url,
        "dnd": settings.dnd_service_url,
        "custom": settings.custom_service_url,
    }


def _bearer_token(request: Request | WebSocket) -> str:
    header = request.headers.get("authorization", "")
    if header.startswith("Bearer "):
        return header[7:].strip()
    return ""


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class PortalService:
    def __init__(
        self,
        service_urls: dict[str, str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.service_urls = service_urls or _default_service_urls()
        self.transport = transport
        self.auth = AuthService()

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=self.transport,
            timeout=settings.portal_request_timeout,
        )

    async def mode_profiles(self, token: str) -> list[dict[str, Any]]:
        """向三个模式服务要当前账号的档案，合并成一份统一列表。"""
        profiles: list[dict[str, Any]] = []
        async with self.client() as client:
            for mode, url in self.service_urls.items():
                try:
                    response = await client.get(
                        f"{url.rstrip('/')}/api/v1/me",
                        headers=_auth_headers(token),
                    )
                except Exception:
                    continue
                if response.status_code != 200:
                    continue
                body = response.json() or {}
                for profile in body.get("profiles") or []:
                    profiles.append(
                        {
                            **profile,
                            "mode": mode,
                            "slot": mode,
                            "family": mode,
                        }
                    )
        return profiles

    async def enrich(self, account: dict[str, Any]) -> dict[str, Any]:
        token = str(account.get("token") or "")
        profiles = await self.mode_profiles(token)
        account["profiles"] = profiles
        account["active_profile"] = profiles[0] if profiles else None
        return account

    def user_with_email(self) -> dict[str, Any]:
        user_id = current_user_ctx.get()
        if user_id is None:
            return {}
        with db_session() as session:
            user = session.get(User, user_id)
            if user is None:
                return {}
            identity = session.scalar(
                select(UserIdentity).where(UserIdentity.user_id == user.id)
            )
            return {
                "id": user.id,
                "public_id": user.public_id,
                "display_name": user.display_name,
                "avatar_url": user.avatar_url,
                "email": identity.email if identity else "",
            }

    async def mode_summaries(self, token: str) -> list[dict[str, Any]]:
        """进入模式前的一屏摘要：档案、角色数、最近冒险、服务可用性。"""
        async with self.client() as client:

            async def one(mode: str, url: str) -> dict[str, Any]:
                base = url.rstrip("/")
                try:
                    me_response = await client.get(
                        f"{base}/api/v1/me",
                        headers=_auth_headers(token),
                        timeout=5,
                    )
                except Exception as exc:
                    return {
                        "mode": mode,
                        "available": False,
                        "error": str(exc),
                    }
                if me_response.status_code != 200:
                    return {
                        "mode": mode,
                        "available": False,
                        "error": f"模式服务返回 {me_response.status_code}",
                    }
                body = me_response.json() or {}
                profile = body.get("active_profile")
                if not profile and body.get("profiles"):
                    profile = body["profiles"][0]
                if not profile:
                    return {
                        "mode": mode,
                        "available": False,
                        "error": "没有可用档案",
                    }
                profile = {
                    **profile,
                    "mode": mode,
                    "slot": mode,
                    "family": mode,
                }
                character_count = 0
                last_adventure = None
                try:
                    characters = await client.get(
                        f"{base}/api/v1/me/characters",
                        params={"profile_id": profile["id"]},
                        headers=_auth_headers(token),
                        timeout=5,
                    )
                    if characters.status_code == 200:
                        items = characters.json().get("items") or []
                        character_count = len(items)
                        last_adventure = next(
                            (
                                item["last_adventure"]
                                for item in items
                                if item.get("last_adventure")
                            ),
                            None,
                        )
                except Exception:
                    pass
                return {
                    "mode": mode,
                    "available": True,
                    "profile": profile,
                    "character_count": character_count,
                    "last_adventure": last_adventure,
                    "error": None,
                }

            results = await asyncio.gather(
                *[one(mode, url) for mode, url in self.service_urls.items()]
            )
            return list(results)

    async def proxy(self, request: Request, path: str) -> Response:
        mode = request.headers.get("X-Mode") or request.query_params.get("mode")
        if not mode:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "code": "MODE_REQUIRED",
                        "message": "请先选择游戏模式（X-Mode: coc/dnd/custom）",
                    }
                },
            )
        if mode not in self.service_urls:
            return JSONResponse(
                status_code=400,
                content={
                    "error": {
                        "code": "MODE_INVALID",
                        "message": f"未知模式：{mode}",
                    }
                },
            )
        url = f"{self.service_urls[mode].rstrip('/')}/api/v1/{path}"
        headers = {
            key: value
            for key, value in request.headers.items()
            if key.lower()
            in {"authorization", "content-type", "accept", "x-profile-id"}
        }
        params = [
            (key, value)
            for key, value in request.query_params.multi_items()
            if key != "mode"
        ]
        body = await request.body()
        client = self.client()
        try:
            upstream_request = client.build_request(
                request.method,
                url,
                headers=headers,
                params=params,
                content=body,
            )
            response = await client.send(upstream_request, stream=True)
        except Exception as exc:
            await client.aclose()
            return JSONResponse(
                status_code=502,
                content={
                    "error": {
                        "code": "MODE_SERVICE_UNAVAILABLE",
                        "message": f"{mode} 服务不可用：{exc}",
                    }
                },
            )
        content_type = response.headers.get("content-type", "application/json")
        if "text/event-stream" in content_type:
            # SSE 必须边收边转，否则 Portal 缓冲会把逐字输出重新变成一次性返回。
            return self._stream_response(response, client)
        try:
            content = await response.aread()
            status_code = response.status_code
        finally:
            await response.aclose()
            await client.aclose()
        return Response(
            content=content,
            status_code=status_code,
            media_type=content_type,
        )

    @staticmethod
    def _stream_response(
        response: httpx.Response, client: httpx.AsyncClient
    ) -> StreamingResponse:
        async def body() -> AsyncIterator[bytes]:
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()
                await client.aclose()

        return StreamingResponse(
            body(),
            status_code=response.status_code,
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            },
        )


def create_portal_app(
    service_urls: dict[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    init_db()
    app = FastAPI(title="trpg-agent portal", version="0.1.0")
    portal = PortalService(service_urls=service_urls, transport=transport)
    static_dir = Path(settings.static_dir)

    @app.middleware("http")
    async def auth_context(request: Request, call_next):
        path = request.url.path
        public_auth = {
            "/api/v1/auth/login",
            "/api/v1/auth/register",
            "/api/v1/auth/demo",
            "/health",
            "/",
        }
        if path.startswith("/api/v1") and path not in public_auth:
            token = _bearer_token(request)
            if not token:
                return JSONResponse(
                    status_code=401,
                    content={
                        "error": {
                            "code": "AUTH_REQUIRED",
                            "message": "请先登录",
                        }
                    },
                )
            user_id = verify_token(token)
            if user_id is None:
                return JSONResponse(
                    status_code=401,
                    content={
                        "error": {
                            "code": "AUTH_INVALID",
                            "message": "登录已失效，请重新登录",
                        }
                    },
                )
            ctx = current_user_ctx.set(user_id)
            try:
                return await call_next(request)
            finally:
                current_user_ctx.reset(ctx)
        return await call_next(request)

    @app.middleware("http")
    async def no_cache_shell(request: Request, call_next):
        """入口 HTML/静态资源强制回源，避免浏览器继续用旧版前端。"""
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith(("/static/", "/assets/")):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "portal",
            "modes": list(portal.service_urls),
        }

    @app.post("/api/v1/auth/register")
    async def register(payload: AuthRegisterRequest) -> dict[str, Any]:
        account = portal.auth.register(
            payload.email, payload.password, payload.display_name
        )
        account["user"]["email"] = payload.email
        return await portal.enrich(account)

    @app.post("/api/v1/auth/login")
    async def login(payload: AuthLoginRequest) -> dict[str, Any]:
        account = portal.auth.login(payload.email, payload.password)
        account["user"]["email"] = payload.email
        return await portal.enrich(account)

    @app.post("/api/v1/auth/demo")
    async def demo() -> dict[str, Any]:
        """统一入口的 demo 账号：Portal 签 token，三个模式各自建镜像与档案。"""
        with db_session() as session:
            user = GameRepository().get_or_create_demo_user(session)
            user_id = user.id
            user_dict = {
                "id": user.id,
                "public_id": user.public_id,
                "display_name": user.display_name,
                "avatar_url": user.avatar_url,
                "email": "",
            }
        account = {"token": issue_token(user_id), "user": user_dict}
        return await portal.enrich(account)

    @app.get("/api/v1/auth/me")
    async def auth_me(request: Request) -> dict[str, Any]:
        token = _bearer_token(request)
        profiles = await portal.mode_profiles(token)
        return {"user": portal.user_with_email(), "profiles": profiles}

    @app.get("/api/v1/me")
    async def me(request: Request) -> dict[str, Any]:
        token = _bearer_token(request)
        profiles = await portal.mode_profiles(token)
        return {
            "user": portal.user_with_email(),
            "active_profile": profiles[0] if profiles else None,
            "profiles": profiles,
        }

    @app.get("/api/v1/portal/modes")
    async def portal_modes(request: Request) -> dict[str, Any]:
        token = _bearer_token(request)
        return {"items": await portal.mode_summaries(token)}

    @app.get("/api/v1/me/profiles")
    async def me_profiles(request: Request) -> dict[str, Any]:
        token = _bearer_token(request)
        return {"items": await portal.mode_profiles(token)}

    @app.post("/api/v1/me/active-profile")
    async def active_profile(
        payload: ActiveModeRequest, request: Request
    ) -> dict[str, Any]:
        token = _bearer_token(request)
        if payload.mode not in portal.service_urls:
            raise GameError("MODE_INVALID", f"未知模式：{payload.mode}", 400)
        url = (
            f"{portal.service_urls[payload.mode].rstrip('/')}"
            "/api/v1/me/active-profile"
        )
        async with portal.client() as client:
            response = await client.post(
                url,
                headers=_auth_headers(token),
                json={"profile_id": payload.profile_id},
            )
        if response.status_code >= 400:
            return JSONResponse(
                status_code=response.status_code, content=response.json()
            )
        profile = response.json()
        return {
            **profile,
            "mode": payload.mode,
            "slot": payload.mode,
            "family": payload.mode,
        }

    @app.api_route(
        "/api/v1/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    )
    async def proxy_api(path: str, request: Request) -> Response:
        return await portal.proxy(request, path)

    @app.websocket("/ws/rooms/{room_id}")
    async def proxy_ws(websocket: WebSocket, room_id: int) -> None:
        mode = websocket.query_params.get("mode") or websocket.headers.get("x-mode")
        if mode not in portal.service_urls:
            await websocket.close(code=1008)
            return
        query = [
            (key, value)
            for key, value in websocket.query_params.multi_items()
            if key != "mode"
        ]
        target = (
            portal.service_urls[mode]
            .replace("https://", "wss://")
            .replace("http://", "ws://")
            .rstrip("/")
            + f"/ws/rooms/{room_id}"
        )
        if query:
            target += "?" + urlencode(query)
        await websocket.accept()
        try:
            async with websockets.connect(target) as upstream:

                async def client_to_upstream() -> None:
                    while True:
                        message = await websocket.receive()
                        if message.get("type") == "websocket.disconnect":
                            return
                        if message.get("text") is not None:
                            await upstream.send(message["text"])
                        elif message.get("bytes") is not None:
                            await upstream.send(message["bytes"])

                async def upstream_to_client() -> None:
                    async for message in upstream:
                        if isinstance(message, bytes):
                            await websocket.send_bytes(message)
                        else:
                            await websocket.send_text(message)

                tasks = [
                    asyncio.create_task(client_to_upstream()),
                    asyncio.create_task(upstream_to_client()),
                ]
                done, pending = await asyncio.wait(
                    tasks, return_when=asyncio.FIRST_COMPLETED
                )
                for task in pending:
                    task.cancel()
                for task in done:
                    with_exc = task.exception()
                    if with_exc:
                        raise with_exc
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            try:
                await websocket.close()
            except Exception:
                pass

    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    react_assets = resolve_frontend_assets_dir()
    if react_assets is not None:
        app.mount("/assets", StaticFiles(directory=react_assets), name="react-assets")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(resolve_frontend_index(static_dir))

    if str(settings.frontend_mode or "").strip().lower() == "react":

        @app.get("/{full_path:path}")
        def spa_fallback(full_path: str) -> FileResponse:
            if full_path.startswith(("api/", "ws/", "static/", "assets/")):
                raise HTTPException(status_code=404)
            return FileResponse(resolve_frontend_index(static_dir))

    @app.exception_handler(GameError)
    def game_error_handler(_request: Request, exc: GameError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    return app
