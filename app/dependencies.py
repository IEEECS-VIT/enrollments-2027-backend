from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, status

from app.config import Settings, get_settings
from app.db import Database, DatabaseError
from app.flags import AppFlagsCache, with_app_flags
from app.db.repository import (
    ApplicationsRepository,
    AttemptsRepository,
    ConfigRepository,
    DomainsRepository,
    QuestionsRepository,
    ResponsesRepository,
    ResultsRepository,
    RoundsRepository,
    RoundQuestionConfigRepository,
    UsersRepository,
)


@lru_cache
def get_database() -> Database:
    """
    Gets the Database class instance

    The instance is supposed to be a singleton and shared across
    all repository classes
    """
    return Database()


def get_config_repository(
    db: Annotated[Database, Depends(get_database)],
) -> ConfigRepository:
    """
    Provides a ConfigRepository bound to the shared Database instance
    """
    return ConfigRepository(db)


def get_users_repository(
    db: Annotated[Database, Depends(get_database)],
) -> UsersRepository:
    """
    Provides a UsersRepository bound to the shared Database instance
    """
    return UsersRepository(db)


def get_rounds_repository(
    db: Annotated[Database, Depends(get_database)],
) -> RoundsRepository:
    return RoundsRepository(db)


def get_results_repository(
    db: Annotated[Database, Depends(get_database)],
) -> ResultsRepository:
    return ResultsRepository(db)


@lru_cache(maxsize=1)
def get_domains_repository(
    db: Annotated[Database, Depends(get_database)],
) -> DomainsRepository:
    """Reuse the catalog cache across requests for the same database."""
    repository = DomainsRepository(db)
    repository.CATALOG_TTL_SECONDS = get_settings().catalog_cache_seconds
    return repository


def get_applications_repository(
    db: Annotated[Database, Depends(get_database)],
) -> ApplicationsRepository:
    return ApplicationsRepository(db)


def get_questions_repository(
    db: Annotated[Database, Depends(get_database)],
) -> QuestionsRepository:
    return QuestionsRepository(db)


def get_round_config_repository(
    db: Annotated[Database, Depends(get_database)],
) -> RoundQuestionConfigRepository:
    """
    Provides a RoundQuestionConfigRepository bound to the shared Database instance
    """
    return RoundQuestionConfigRepository(db)


def get_responses_repository(
    db: Annotated[Database, Depends(get_database)],
    applications: Annotated[ApplicationsRepository, Depends(get_applications_repository)],
) -> ResponsesRepository:
    return ResponsesRepository(db, applications)


def get_attempts_repository(
    db: Annotated[Database, Depends(get_database)],
) -> AttemptsRepository:
    return AttemptsRepository(db)


@lru_cache(maxsize=1)
def get_app_flags_cache(
    db: Annotated[Database, Depends(get_database)],
) -> AppFlagsCache:
    """One flags cache per worker, shared across requests for the same database."""
    return AppFlagsCache(ConfigRepository(db))


def get_request_settings(
    settings: Annotated[Settings, Depends(get_settings)],
    flags: Annotated[AppFlagsCache, Depends(get_app_flags_cache)],
) -> Settings:
    """Settings for this request, with the admin's ``APP_FLAGS`` applied.

    Use this instead of ``get_settings`` wherever the cycle, published rounds,
    quiz grace, enrollment or domain-selection flags are read.

    Raises:
        HTTPException: 503 if the flags have never been readable.
    """
    try:
        stored = flags.get(settings.app_flags_cache_seconds)
    except DatabaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="database_unavailable",
        ) from exc
    return with_app_flags(settings, stored)
