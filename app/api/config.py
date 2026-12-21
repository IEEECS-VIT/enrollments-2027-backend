from __future__ import annotations

from datetime import datetime
from threading import Lock
from time import monotonic

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict

from app.config import Settings
from app.db import DatabaseError
from app.db.models import RoundStatus
from app.db.repository import DomainsRepository, RoundsRepository
from app.db.repository.rounds_repository import MultipleActiveRoundsError
from app.dependencies import get_request_settings, get_domains_repository, get_rounds_repository


class SubdomainConfig(BaseModel):
    code: str
    name: str
    desc: str


class DomainConfig(BaseModel):
    code: str
    name: str
    desc: str
    subdomains: list[SubdomainConfig]


class ActiveRoundConfig(BaseModel):
    cycle: int
    number: int
    status: RoundStatus
    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ConfigFlags(BaseModel):
    enrollment_open: bool
    domain_selection_enabled: bool


class ConfigResponse(BaseModel):
    current_cycle: int | None
    ongoing_cycle: int | None
    flags: ConfigFlags
    domains: list[DomainConfig]
    active_round: ActiveRoundConfig | None


router = APIRouter(tags=["config"])

_config_cache_lock = Lock()


def _flags_key(settings: Settings) -> tuple:
    """The flags a ``/config`` response depends on; a change rebuilds it at once."""
    return (settings.current_cycle, settings.enrollment_open, settings.domain_selection_enabled)


@router.get(
    "/config",
    response_model=ConfigResponse,
    summary="Get public portal configuration",
    responses={409: {"description": "Multiple rounds are active in the current cycle."}},
)
def get_config(
    request: Request,
    settings: Settings = Depends(get_request_settings),
    domains_repository: DomainsRepository = Depends(get_domains_repository),
    rounds_repository: RoundsRepository = Depends(get_rounds_repository),
) -> ConfigResponse:
    """Return enrollment settings, catalog, and active round for the frontend.

    Every page calls this without signing in, so each worker reuses the built
    response for ``CONFIG_CACHE_SECONDS`` while the flags are unchanged.
    Errors are never cached.
    """
    ttl = settings.config_cache_seconds
    key = _flags_key(settings)
    if ttl > 0:
        with _config_cache_lock:
            cached = getattr(request.app.state, "config_cache", None)
        if cached is not None and cached[0] == key and monotonic() < cached[1]:
            return cached[2]

    response = _build_config(settings, domains_repository, rounds_repository)
    if ttl > 0:
        with _config_cache_lock:
            request.app.state.config_cache = (key, monotonic() + ttl, response)
    return response


def _build_config(
    settings: Settings,
    domains_repository: DomainsRepository,
    rounds_repository: RoundsRepository,
) -> ConfigResponse:
    try:
        active_round = rounds_repository.get_active_round(settings.current_cycle)
        domains, subdomains = domains_repository.get_catalog()
    except MultipleActiveRoundsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="multiple_active_rounds",
        ) from exc
    except DatabaseError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="database_unavailable",
        ) from exc

    subdomains_by_domain: dict[str, list[SubdomainConfig]] = {}
    for subdomain in subdomains:
        subdomains_by_domain.setdefault(subdomain.domain_code, []).append(
            SubdomainConfig(code=subdomain.code, name=subdomain.name, desc=subdomain.desc)
        )

    return ConfigResponse(
        current_cycle=settings.current_cycle,
        ongoing_cycle=settings.current_cycle if settings.enrollment_open else None,
        flags=ConfigFlags(
            enrollment_open=settings.enrollment_open,
            domain_selection_enabled=settings.domain_selection_enabled,
        ),
        domains=[
            DomainConfig(
                code=domain.code,
                name=domain.name,
                desc=domain.desc,
                subdomains=subdomains_by_domain.get(domain.code, []),
            )
            for domain in domains
        ],
        active_round=(ActiveRoundConfig.model_validate(active_round) if active_round else None),
    )
