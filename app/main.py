from __future__ import annotations

import logging
from contextlib import asynccontextmanager

import anyio

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.auth import router as auth_router
from app.api.applications import router as applications_router
from app.api.config import router as config_router
from app.api.health import router as health_router
from app.api.rounds import router as rounds_router
from app.auth.firebase import init_firebase
from app.config import get_settings
from app.db import DatabaseError, InvalidRequestError
from app.dependencies import get_app_flags_cache, get_database
from app.rate_limit import RateLimitMiddleware, SlidingWindowLimiter

logger = logging.getLogger(__name__)


def _warm_app_flags() -> None:
    """Read ``APP_FLAGS`` once at startup so the first requests are fast.

    Optional: on failure, requests read the row themselves and answer 503
    until it can be read.
    """
    settings = get_settings()
    try:
        get_app_flags_cache(get_database()).get(settings.app_flags_cache_seconds)
    except Exception:
        logger.warning("APP_FLAGS could not be read at startup", exc_info=True)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize Firebase Admin SDK on startup and size the worker thread pool."""
    # Synchronous endpoints run in this pool. Each thread keeps its own
    # DynamoDB resource, so the pool size bounds per-worker memory.
    anyio.to_thread.current_default_thread_limiter().total_tokens = get_settings().threadpool_size
    init_firebase()
    _warm_app_flags()
    yield


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    settings = get_settings()
    is_production = settings.app_env.strip().lower() == "production"

    app = FastAPI(
        title="IEEE-CS Enrollments 2027",
        version="0.1.0",
        lifespan=lifespan,
        # The interactive docs and schema stay off in production.
        docs_url=None if is_production else "/docs",
        redoc_url=None if is_production else "/redoc",
        openapi_url=None if is_production else "/openapi.json",
    )

    @app.exception_handler(DatabaseError)
    async def database_unavailable(_request: Request, _exc: DatabaseError) -> JSONResponse:
        # Routes map expected database failures themselves; this catches the rest.
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": "database_unavailable"},
        )

    @app.exception_handler(InvalidRequestError)
    async def invalid_request(_request: Request, _exc: InvalidRequestError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": "invalid_request"},
        )

    # Per-request state, one set per app so separate apps never share counters.
    app.state.user_rate_limiter = SlidingWindowLimiter()
    app.state.config_cache = None

    # Added before CORS, so CORS wraps it: preflights pass and 429s carry
    # CORS headers for allowed origins.
    app.add_middleware(
        RateLimitMiddleware,
        settings=settings,
        limiter=SlidingWindowLimiter(),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router)
    app.include_router(applications_router)
    app.include_router(rounds_router)
    app.include_router(config_router)
    app.include_router(health_router)

    return app


app = create_app()
