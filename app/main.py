from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.api.ws import router as ws_router
from app.application.agent_job_service import AgentJobWorker
from app.application.narrative_job_service import NarrativeQualityJobWorker
from app.application.narrative_regression_service import NarrativeRegressionWorker
from app.application.ai_player_service import AIPlayerWorker, TurnTimeoutWorker
from app.application.world_clock_service import WorldClockWorker
from app.application.auth_service import verify_token
from app.application.game_service import refresh_room_content_views
from app.config import (
    resolve_frontend_assets_dir,
    resolve_frontend_index,
    settings,
)
from app.domain.auth_context import current_user_id as current_user_ctx
from app.domain.errors import GameError
from app.infrastructure.db.session import init_db


def create_app() -> FastAPI:
    app = FastAPI(title="trpg-agent MVP", version="0.1.0")
    init_db()
    # 内容包只影响展示的字段回填旧房间；失败不阻断启动。
    try:
        refresh_room_content_views()
    except Exception:
        pass
    worker = AgentJobWorker()
    ai_worker = AIPlayerWorker()
    timeout_worker = TurnTimeoutWorker()
    world_clock_worker = WorldClockWorker()
    narrative_quality_worker = NarrativeQualityJobWorker()
    narrative_regression_worker = NarrativeRegressionWorker()

    @app.on_event("startup")
    def start_agent_worker() -> None:
        if settings.agent_worker_enabled:
            worker.start()
        if settings.ai_autoplay_enabled:
            ai_worker.start()
        if settings.turn_timeout_enabled:
            timeout_worker.start()
        if settings.world_clock_enabled:
            world_clock_worker.start()
        if settings.narrative_quality_worker_enabled:
            narrative_quality_worker.start()
        if settings.narrative_regression_worker_enabled:
            narrative_regression_worker.start()

    @app.on_event("shutdown")
    def stop_agent_worker() -> None:
        worker.stop()
        ai_worker.stop()
        timeout_worker.stop()
        world_clock_worker.stop()
        narrative_quality_worker.stop()
        narrative_regression_worker.stop()

    app.include_router(router)
    app.include_router(ws_router)
    static_dir = Path(settings.static_dir)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")
    react_assets = resolve_frontend_assets_dir()
    if react_assets is not None:
        app.mount("/assets", StaticFiles(directory=react_assets), name="react-assets")

    @app.middleware("http")
    async def auth_context(request: Request, call_next):
        """Bearer token → 请求级当前用户；无 token 时保持 demo 兼容。"""
        path = request.url.path
        public_auth = {"/api/v1/auth/login", "/api/v1/auth/register"}
        if path.startswith("/api/v1") and path not in public_auth:
            header = request.headers.get("Authorization", "")
            if header.startswith("Bearer "):
                user_id = verify_token(header[7:].strip())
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
                token = current_user_ctx.set(user_id)
                try:
                    return await call_next(request)
                finally:
                    current_user_ctx.reset(token)
        return await call_next(request)

    @app.middleware("http")
    async def no_cache_shell(request: Request, call_next):
        """入口 HTML 与静态资源强制回源，避免浏览器继续用旧版创建角色面板。"""
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith(("/static/", "/assets/")):
            response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(resolve_frontend_index(static_dir))

    @app.get("/quality-platform")
    def quality_platform_page() -> FileResponse:
        """叙事质量中台独立控制台（评测/改写/趋势/经验卡治理）。"""
        return FileResponse(Path(settings.static_dir) / "quality_platform.html")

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


app = create_app()
