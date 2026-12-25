"""
FastAPI application: JSON API under /api, the single-page website at /.

One process runs everything — web server, background scheduler and the
Telegram bot — so it fits on a single free VM. Set DASHBOARD_PASSWORD to put
the whole site behind HTTP Basic auth before exposing it to the internet.
"""

from __future__ import annotations

import base64
import logging
import secrets
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from stocksage import __version__, background, db, scheduler
from stocksage.alerts import bot
from stocksage.api import analyzer, ipos, monitor, portfolio, system
from stocksage.config import STORAGE_WARNING, WEB_DIR, config
from stocksage.market import symbols
from stocksage.watchlist import service as watchlist

log = logging.getLogger(__name__)

OPEN_PATHS = ("/api/health",)  # for uptime monitors


def _bootstrap() -> None:
    """Network-dependent first-run setup, off the startup path."""
    try:
        symbols.ensure_master()
    except Exception as e:  # NSE unreachable: seeding falls back to Yahoo names
        log.warning("Symbol master download failed: %s", e)
    watchlist.seed_defaults_once()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if config.ephemeral_disk and not db.is_postgres():
        log.error(STORAGE_WARNING)
    db.init_db()
    db.execute("UPDATE analyses SET status = 'failed', progress = 'Failed', error = 'Interrupted by a restart — "
               "run it again.' WHERE status = 'processing'")
    db.execute("UPDATE job_runs SET status = 'error', error = 'Interrupted by a restart' WHERE status = 'running'")
    db.execute("UPDATE ipos SET analysis_status = 'failed', analysis_progress = 'Failed', analysis_error = "
               "'Interrupted by a restart — run it again.' WHERE analysis_status = 'running'")
    scheduler.load_holidays()
    background.submit(_bootstrap)
    if config.run_scheduler:
        scheduler.start()
        bot.start()
    else:
        log.info("RUN_SCHEDULER is off — serving the website only")
    yield
    scheduler.stop()
    db.close()


def _authorised(header: str | None) -> bool:
    if not header or not header.lower().startswith("basic "):
        return False
    try:
        user, _, pwd = base64.b64decode(header[6:]).decode("utf-8").partition(":")
    except (ValueError, UnicodeDecodeError):
        return False
    return (secrets.compare_digest(user.encode(), config.dashboard_username.encode())
            and secrets.compare_digest(pwd.encode(), config.dashboard_password.encode()))


def create_app() -> FastAPI:
    app = FastAPI(title="Stock Sage", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")

    if config.dashboard_password:
        @app.middleware("http")
        async def basic_auth(request: Request, call_next):
            if request.url.path in OPEN_PATHS or _authorised(request.headers.get("authorization")):
                return await call_next(request)
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Stock Sage"'})

    @app.middleware("http")
    async def cache_headers(request: Request, call_next):
        response = await call_next(request)
        # API data is live; site files revalidate (cheap 304s) so updates show up at once.
        response.headers.setdefault("Cache-Control", "no-store" if request.url.path.startswith("/api/") else "no-cache")
        return response

    @app.exception_handler(Exception)
    async def crash(request: Request, exc: Exception):
        log.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": f"Internal error: {type(exc).__name__}"}, status_code=500)

    for module in (system, monitor, portfolio, analyzer, ipos):
        app.include_router(module.router, prefix="/api")

    @app.get("/api/{path:path}", include_in_schema=False)
    def api_not_found(path: str):
        return JSONResponse({"detail": f"No such endpoint: /api/{path}"}, status_code=404)

    app.mount("/", StaticFiles(directory=WEB_DIR, html=True), name="web")
    return app
