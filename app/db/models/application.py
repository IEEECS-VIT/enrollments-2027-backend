from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field


class ApplicationStatus(StrEnum):
    """
    Represents the current status of a user's application

    Values:
        IN_PROGRESS: The application has been created but no final decision has been reached yet
        ACCEPTED: The application has been accepted
        REJECTED: The application has been rejected
    """

    IN_PROGRESS = "in_progress"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class Application(BaseModel):
    """
    Represents an application made by a user in a specific (sub)domain

    Attributes:
        id: Unique identifier for the application (e.g., "001").
        user_id: Identifier of the user who submitted the application.
        cycle: Enrollment cycle year (e.g., 2026).
        domain_code: Code of the selected parent domain.
        subdomain_code: Code of the selected subdomain.
        status: Current application status.
            Defaults to ApplicationStatus.IN_PROGRESS.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    id: str
    user_id: str
    cycle: int
    domain_code: str
    subdomain_code: str
    status: ApplicationStatus = ApplicationStatus.IN_PROGRESS

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
