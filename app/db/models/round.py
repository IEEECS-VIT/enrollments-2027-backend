from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field


class RoundStatus(StrEnum):
    """
    Represents the current status of the round

    Values:
        DRAFT: The round is being configured and may be visible only in debug mode
        ACTIVE: The round is currently active
        CLOSED: The round is closed and will no longer be accepting submissions
    """

    DRAFT = "draft"
    ACTIVE = "active"
    CLOSED = "closed"


class Round(BaseModel):
    """
    Represents the individual recruitment round within the cycle

    Attributes:
        cycle: Enrollment cycle year to which the round belongs.
        number: Sequential round number within the cycle. Must be greater than or equal to 1.
        status: Current lifecycle status of the round. Defaults to RoundStatus.DRAFT.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    cycle: int
    number: int = Field(ge=1)
    status: RoundStatus = RoundStatus.DRAFT

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
