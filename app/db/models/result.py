from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field


class ResultStatus(StrEnum):
    """
    Represents the status of the result

    Values:
        PENDING: The admin site recorded a score but has not applied a
            cutoff yet. This is not a decision: it never unlocks the next
            round and is never shown to the applicant.
        QUALIFIED: The user has qualified the round
        DISQUALIFIED: The user has been disqualified from the round
    """

    PENDING = "pending"

    QUALIFIED = "qualified"
    DISQUALIFIED = "disqualified"


class RoundResult(BaseModel):
    """
    Represents the outcome for a user in a particular round

    Attributes:
        cycle: Enrollment cycle year to which the result belongs.
        round_number: Recruitment round for which the result was generated.
            Must be greater than or equal to 1.
        application_id: Identifier of the application associated with
            the result.
        score: Numerical score achieved by the student.
            Must be greater than or equal to zero.
        status: Qualification outcome represented by ResultStatus.
            Can be PENDING, QUALIFIED or DISQUALIFIED.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    cycle: int
    round_number: int = Field(ge=1)
    application_id: str
    score: float = Field(ge=0)
    status: ResultStatus

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
