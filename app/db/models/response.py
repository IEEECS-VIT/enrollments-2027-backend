from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class Response(BaseModel):
    """
    Represents a user's answer to a question

    Attributes:
        id: Identifier of the question being answered (e.g., "001").
            Matches the corresponding Question.id.
        cycle: Enrollment cycle year in which the response was submitted.
        round_number: Recruitment round associated with the response.
            Must be greater than or equal to 1.
        application_id: Identifier of the application submitting
            the response.
        response: Submitted answer represented as a string.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    id: str
    cycle: int
    round_number: int = Field(ge=1)
    application_id: str
    response: str

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
