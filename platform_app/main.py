"""FastAPI application entry point for the BetterForward platform."""

from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from platform_app.compose_secrets import compose_credentials
from platform_app.db import initialize_db
from platform_app.routers import admin, ai, auth, backups, bots, bot_config, inbox, webhook
from platform_app.bot_manager import BotManager
from platform_app import verification
from platform_app.master_bot import MasterBot
from platform_app.settings import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncExitStack() as services:
        services.enter_context(compose_credentials())
        settings = get_settings()
        settings.validate_secrets()
        initialize_db(settings)
        app.state.master = MasterBot(settings)
        services.push_async_callback(run_in_threadpool, app.state.master.shutdown)
        app.state.manager = BotManager(settings)
        services.push_async_callback(run_in_threadpool, app.state.manager.shutdown)
        app.state.manager.alert = app.state.master.notify
        await run_in_threadpool(app.state.master.start)
        await run_in_threadpool(app.state.manager.restore)
        yield


def create_app() -> FastAPI:
    app = FastAPI(title="BetterForward Platform", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        # Validation input can contain an entire login or bot configuration payload.
        errors = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    # FastAPI tries routers in order. Keep incoming updates ahead of console routes.
    app.include_router(webhook.router)
    app.include_router(auth.router)
    app.include_router(admin.router)
    app.include_router(bots.router)
    app.include_router(bot_config.router)
    app.include_router(ai.router)
    app.include_router(inbox.router)
    app.include_router(verification.router)
    app.include_router(backups.router)
    web_dist = Path(__file__).resolve().parents[1] / "web" / "dist"
    assets = web_dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=assets), name="web-assets")

    @app.get("/{path:path}")
    async def spa_fallback(path: str):
        index = web_dist / "index.html"
        reserved = path in {"api", "webhook"} or path.startswith(("api/", "webhook/"))
        if index.is_file() and not reserved:
            return FileResponse(index)
        return JSONResponse({"detail": "Not found"}, status_code=404)

    return app


app = create_app()
