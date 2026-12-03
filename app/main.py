from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.api.ws import router as ws_router
from app.config import settings
from app.domain.errors import GameError
from app.infrastructure.db.session import init_db


def create_app() -> FastAPI:
    app = FastAPI(title="trpg-agent MVP", version="0.1.0")
    init_db()
    app.include_router(router)
    app.include_router(ws_router)
    static_dir = Path(settings.static_dir)
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok"}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(static_dir / "index.html")

    @app.exception_handler(GameError)
    def game_error_handler(_request: Request, exc: GameError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    return app


app = create_app()
