from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class RoundAttempt(BaseModel):
    """Represents an applicant's started attempt for a recruitment round.

    Attributes:
        cycle: Enrollment cycle year to which the attempt belongs.
        round_number: Recruitment round number (starting at 1).
        application_id: Identifier of the application attempting the round.
        question_ids: Ordered list of question IDs assigned to this attempt.
        started_at: Server timestamp when the attempt was started.
        expires_at: Optional server-computed deadline for timed rounds.
        created_at: Timestamp when the record was created.
        last_modified_at: Timestamp when the record was last modified.
    """

    cycle: int
    round_number: int = Field(ge=1)
    application_id: str
    question_ids: list[str]
    started_at: datetime
    expires_at: datetime | None = None

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
