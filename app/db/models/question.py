from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from pydantic import BaseModel, ConfigDict, Field, model_validator


class QuestionType(StrEnum):
    """
    Defines the format of the question

    Values:
        MCQ: Multiple-choice question with single correct answer
        SUBJECTIVE: Short answer type question
    """

    MCQ = "mcq"
    SUBJECTIVE = "subjective"


class Question(BaseModel):
    """
    Represents a question belonging to a particular round and subdomian

    Attributes:
        id: Unique identifier for the question (e.g., "001").
        cycle: Enrollment cycle year to which the question belongs.
        round_number: Recruitment round in which the question appears.
            Must be greater than or equal to 1.
        subdomain_code: Code of the subdomain associated with the question.
        type: Question format, represented by QuestionType.
        question: Actual question text. Must not be empty.
        options: Mapping of option keys to their corresponding text.
            Used only for MCQ questions. Defaults to None.
        correct: Key identifying the correct MCQ option.
            Must correspond to one of the keys in options.
            Defaults to None.
        timed: Whether the question has a time limit or not
        time_seconds: The time limit of the particular question
            Used only for questions which are timed
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    id: str
    cycle: int
    round_number: int = Field(ge=1)
    subdomain_code: str
    type: QuestionType
    question: str = Field(min_length=1)
    options: dict[str, str] | None = None
    correct: str | None = None
    timed: bool = False
    time_seconds: int | None = Field(default=None, gt=0)

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )

    @model_validator(mode="after")
    def _check_timing(self) -> Question:
        if self.timed and self.time_seconds is None:
            raise ValueError("`time_seconds` is required when `timed` is true")
        if not self.timed and self.time_seconds is not None:
            raise ValueError("`time_seconds` must be empty when `timed` is false")
        return self

    @model_validator(mode="after")
    def _check_by_type(self) -> Question:
        if self.type is QuestionType.MCQ:
            if self.options is None or len(self.options) < 2:
                raise ValueError("MCQ needs at least 2 options")
            if self.correct not in self.options:
                raise ValueError("`correct` must be one of the option keys")
        else:
            if self.options is not None or self.correct is not None:
                raise ValueError("Subjective questions have no options/correct")
        return self
