from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

LoginStatus = Literal["registered", "registration_required", "not_listed"]

class UserOut(BaseModel):
    """Public representation of a registered user

    ``firebase_uid`` is intentionally excluded: the frontend already has the
    Firebase user object and has no reason to see the UID in API responses.
    """
    id: str
    username: str | None = None
    name: str
    reg_no: str
    email: EmailStr
    mobile_no: str | None = None
    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(from_attributes=True)

class GoogleProfile(BaseModel):
    """Profile information taken from the verified Google-Firebase token"""
    name: str | None = None
    email: EmailStr
    picture: str | None = None

class LoginResponse(BaseModel):
    """Result of ``POST /auth/login``.

    ``status`` tells the frontend which screen to show next:
        - ``registered``: user exists, ``user`` is populated.
        - ``registration_required``: user is authenticated but has no profile,
          so ``profile`` is populated with prefilled onboarding data.
    """
    status: LoginStatus
    user: UserOut | None = None
    profile: GoogleProfile | None = None

class RegisterRequest(BaseModel):
    """Payload for ``POST /auth/register`` (first-login onboarding).

    ``email`` and ``firebase_uid`` are deliberately absent: both are derived
    from the verified token, never trusted from the client.
    """
    username: str = Field(
        pattern=r"^[a-z0-9_]{3,30}$",
        examples=["sayujya"],
    )
    mobile_no: str = Field(
        pattern=r"^[6-9]\d{9}$",
        examples=["9876543210"],
    )
    name: str | None = Field(default=None, min_length=1, max_length=100)

    model_config = ConfigDict(
        str_strip_whitespace=True,
        extra="forbid",
    )

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value
