"""Request and response contracts for applicant application endpoints."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import ApplicationStatus, RoundStatus
from app.rounds.schemas import MAX_ID_LENGTH, RoundResultOut


class CreateApplicationRequest(BaseModel):
    """Select a catalog domain and subdomain in the current cycle."""

    domain: str = Field(min_length=1, max_length=MAX_ID_LENGTH)
    subdomain: str = Field(min_length=1, max_length=MAX_ID_LENGTH)

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class ApplicationOut(BaseModel):
    """An application owned by the authenticated user."""

    id: str
    cycle: int
    domain_code: str
    subdomain_code: str
    status: ApplicationStatus
    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DashboardRound(BaseModel):
    """Round availability and progress; unpublished results are omitted."""

    number: int
    status: RoundStatus
    state: Literal[
        "locked", "available", "in_progress", "expired", "awaiting_result",
        "qualified", "disqualified",
    ]
    started_at: datetime | None = None
    expires_at: datetime | None = None
    result: RoundResultOut | None = None


class DashboardApplication(ApplicationOut):
    """Application summary with its configured rounds and progress."""

    rounds: list[DashboardRound]


class DashboardResponse(BaseModel):
    applications: list[DashboardApplication]
