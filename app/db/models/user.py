from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, EmailStr


class User(BaseModel):
    """
    Represents a user registered in the enrollments portal

    Attributes:
        id: Unique identifier assigned to the user (e.g., "001").
        username: Username that will be chosen on the first login.
        name: Full name of the user. Must not be empty.
        reg_no: VIT registration number in the format 25BCE2349,
        email: User's email address, validated using EmailStr.
        mobile_no: User's mobile number, chosen on the first login.
        firebase_uid: Unique user identifier associated with Firebase authentication.
        created_at: Timestamp of which the object was created.
        last_modified_at: Timestamp of which the object was last modified at.
    """

    id: str
    username: str | None = None
    name: str = Field(min_length=1)
    reg_no: str = Field(pattern=r"^\d{2}[A-Z]{3}\d{4}$")
    email: EmailStr
    mobile_no: str | None = None
    firebase_uid: str | None = None

    created_at: datetime
    last_modified_at: datetime

    model_config = ConfigDict(
        str_strip_whitespace=True, extra="forbid", validate_assignment=True
    )
