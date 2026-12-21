from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import QuestionType, ResultStatus


class QuestionOut(BaseModel):
    """Public representation of a round question shown to an applicant.

    ``correct`` is intentionally omitted so MCQ answer keys are never exposed
    to the frontend during an attempt.
    """

    type: QuestionType
    question: str
    options: dict[str, str] | None = None
    timed: bool = False
    time_seconds: int | None = None

    model_config = ConfigDict(from_attributes=True)


class AttemptResponse(BaseModel):
    """Result of ``POST /applications/{application_id}/rounds/{round_id}/attempt``."""

    questions: dict[str, QuestionOut]
    started_at: datetime
    expires_at: datetime | None = None


class RespondRequest(BaseModel):
    """Payload for ``POST`` and ``PUT`` on ``/applications/{application_id}/rounds/{round_id}/respond``."""

    question_id: str = Field(min_length=1)
    response: str = Field(min_length=1)

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )


class ResponseOut(BaseModel):
    """Public representation of a persisted applicant response."""

    id: str
    cycle: int
    round_number: int
    application_id: str
    response: str
    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SubmittedResponse(BaseModel):
    """One saved answer returned to its author, without grading or question metadata."""

    question_id: str
    response: str
    created_at: datetime
    last_modified_at: datetime


class RoundResultOut(BaseModel):
    """Public representation of a round result once published."""

    cycle: int
    round_number: int
    application_id: str
    score: float
    status: ResultStatus
    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ResultResponse(BaseModel):
    """Result of ``GET /applications/{application_id}/rounds/{round_id}/result``."""

    published: bool
    result: RoundResultOut | None = None


class RoundStatusResponse(BaseModel):
    """Response for ``GET /rounds/{round_id}/status``."""

    status: str
