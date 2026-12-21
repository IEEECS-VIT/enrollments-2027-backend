from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RoundQuestionConfig(BaseModel):
    """Per (cycle, round, subdomain) question composition configuration.

    Controls how many MCQ and subjective questions are served to an applicant
    when they start an attempt for a given round and subdomain.
    """

    cycle: int
    round_number: int = Field(ge=1)
    subdomain_code: str = Field(min_length=1)
    mcq_count: int = Field(default=0, ge=0)
    subjective_count: int = Field(default=0, ge=0)

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
