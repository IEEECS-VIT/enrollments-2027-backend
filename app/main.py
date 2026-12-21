from __future__ import annotations

from contextlib import asynccontextmanager

import anyio

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.applications import router as applications_router
from app.api.config import router as config_router
from app.api.health import router as health_router
from app.api.rounds import router as rounds_router
from app.auth.firebase import init_firebase
from app.config import get_settings
from app.db import Database
from app.db.repository import ConfigRepository


def _load_app_flags_from_db() -> None:
    """Populate the ``Settings`` singleton from the ``APP_FLAGS`` DynamoDB row.

    The row is assumed to always exist in production. Any failure (missing
    table, unavailable DB, etc.) is swallowed so the application keeps running
    on the ``.env`` defaults defined on ``Settings``.
    """
    try:
        flags = ConfigRepository(Database()).get_app_flags()
    except Exception:
        return
    if flags is None:
        return
    settings = get_settings()
    settings.current_cycle = flags.current_cycle
    settings.published_rounds = flags.published_rounds
    settings.quiz_grace_seconds = flags.quiz_grace_seconds
    settings.enrollment_open = flags.enrollment_open
    settings.domain_selection_enabled = flags.domain_selection_enabled


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize Firebase Admin SDK on startup and size the worker thread pool."""
    # Synchronous endpoints run in this pool. Each thread keeps its own
    # DynamoDB resource, so the pool size bounds per-worker memory.
    anyio.to_thread.current_default_thread_limiter().total_tokens = get_settings().threadpool_size
    init_firebase()
    _load_app_flags_from_db()
    yield


def create_app() -> FastAPI:
    """Build the FastAPI application."""
    settings = get_settings()

    app = FastAPI(
        title="IEEE-CS Enrollments 2027",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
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
