import asyncio
import logging
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from api.config import get_settings
from api.db import get_db_conn
from api.routes import (
    receive_geniecampus_webhook,
    receive_whatsapp_webhook,
    router as admissions_router,
    verify_whatsapp_webhook_challenge,
)
from api.ui_routes import ui_router
from mocks.mock_routes import mock_router
from services.payment_first_sync_service import payment_first_sync_loop
from worker.main import worker_loop

_QUERY_SECRET_RE = re.compile(r"([?&](?:token|secret|webhook_token)=)[^&\s\"]+", re.IGNORECASE)


class _AccessLogSecretFilter(logging.Filter):
    """Redact webhook query secrets before uvicorn access logs are emitted."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and record.args:
            record.args = tuple(
                _QUERY_SECRET_RE.sub(r"\1***REDACTED***", a) if isinstance(a, str) else a
                for a in record.args
            )
        if isinstance(record.msg, str) and any(k in record.msg.lower() for k in ("token=", "secret=")):
            record.msg = _QUERY_SECRET_RE.sub(r"\1***REDACTED***", record.msg)
        return True


logging.getLogger("uvicorn.access").addFilter(_AccessLogSecretFilter())

limiter = Limiter(key_func=get_remote_address, default_limits=["120/minute"])


@asynccontextmanager
async def lifespan(_app: FastAPI):
    tasks: list[asyncio.Task] = []
    settings = get_settings()
    if settings.enable_embedded_worker:
        tasks.append(asyncio.create_task(worker_loop(install_signal_handlers=False)))
    elif settings.enable_in_process_sync and settings.geniecampus_payment_sync_enabled:
        tasks.append(asyncio.create_task(payment_first_sync_loop()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass


app = FastAPI(
    title="Intellekt Academy Admissions & Onboarding API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

_settings_for_cors = get_settings()
_cors_origins = [o.strip() for o in (_settings_for_cors.cors_allowed_origins or "").split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or ["http://localhost:8501", "http://127.0.0.1:8501"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
)


@app.middleware("http")
async def prevent_api_response_caching(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response

app.include_router(admissions_router)
app.include_router(ui_router)
app.include_router(mock_router)
app.add_api_route("/webhooks/geniecampus", receive_geniecampus_webhook, methods=["POST"], tags=["Webhooks"])
app.add_api_route("/webhooks/whatsapp", verify_whatsapp_webhook_challenge, methods=["GET"], tags=["Webhooks"])
app.add_api_route("/webhooks/whatsapp", receive_whatsapp_webhook, methods=["POST"], tags=["Webhooks"])


@app.get("/health", tags=["Health"])
async def health_check(request: Request):
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return {"status": "healthy", "database": "connected"}
    except Exception as exc:
        return {"status": "unhealthy", "database": str(exc)}


_static_dir = Path(_settings_for_cors.static_dashboard_dir)
if _static_dir.is_dir():
    _assets_dir = _static_dir / "assets"
    if _assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(_assets_dir)), name="static_assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    async def serve_spa(full_path: str):
        if full_path.startswith(("api/", "webhooks/", "mock/")):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = (_static_dir / full_path).resolve()
        if full_path and candidate.is_file() and candidate.is_relative_to(_static_dir.resolve()):
            return FileResponse(str(candidate))
        return FileResponse(str(_static_dir / "index.html"))
