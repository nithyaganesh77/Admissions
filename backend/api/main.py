from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from api.db import get_db_conn
from api.routes import receive_geniecampus_webhook, router as admissions_router
from api.ui_routes import ui_router
from mocks.mock_routes import mock_router

limiter = Limiter(key_func=get_remote_address, default_limits=["120/minute"])

app = FastAPI(
    title="Intellekt Academy Admissions & Onboarding API",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:8501", "http://127.0.0.1:8501"],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH"],
    allow_headers=["*"],
)

app.include_router(admissions_router)
app.include_router(ui_router)
app.include_router(mock_router)
app.add_api_route("/webhooks/geniecampus", receive_geniecampus_webhook, methods=["POST"], tags=["Webhooks"])


@app.get("/health", tags=["Health"])
async def health_check(request: Request):
    try:
        with get_db_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return {"status": "healthy", "database": "connected"}
    except Exception as exc:
        return {"status": "unhealthy", "database": str(exc)}
