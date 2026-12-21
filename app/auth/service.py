from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timezone

from boto3.dynamodb.conditions import Attr

from app.auth.dependencies import FirebaseClaims
from app.auth.schemas import (
    GoogleProfile,
    LoginResponse,
    RegisterRequest,
    UserOut,
)
from app.db import ConditionFailedError, Database, DatabaseError, TransactPut, TransactUpdate
from app.db.models import User
from app.db.repository import UsersRepository

from fastapi import HTTPException, status

USERNAME_LOCK_PREFIX = "UNIQUE#USERNAME#"
LOCK_SK = "UNIQUE"

class RegistrationConflict(Exception):
    """Raised when a unique registration field is already taken."""
    def __init__(self, field: str) -> None:
        super().__init__(field)
        self.field = field

@dataclass(frozen=True)
class RegisterResult:
    """Outcome of a registration attempt

    Attributes:
        user: the User object if it is created
        created: whether or not the user was created
    """
    user: User
    created: bool


def login(claims: FirebaseClaims, users: UsersRepository) -> LoginResponse:
    """Resolve a verified Firebase user to a login response.

    Args:
        claims: the firebase claims
        users: the UsersRepository to check if the user exists

    Returns:
        ``registration_required`` when no profile exists yet; this is the
        frontend's signal to show the onboarding form.
    """
    user = users.get_user(claims.uid)
    if user is None:
        return LoginResponse(
            status="not_listed",
            profile=GoogleProfile(
                name=claims.name,
                email=claims.email,
                picture=claims.picture,
            ),
        )

    if user.username is None and user.mobile_no is None:
        return LoginResponse(
            status="registration_required",
            profile=GoogleProfile(
                name=claims.name,
                email=claims.email,
                picture=claims.picture,
            ),
        )

    return LoginResponse(
        status="registered",
        user=UserOut.model_validate(user),
    )

def register_user(
    payload: RegisterRequest,
    claims: FirebaseClaims,
    users: UsersRepository,
) -> RegisterResult:
    """Create a user profile for a verified Firebase user.
    
        Args:
        payload: Registration details, including username, registration number, 
            optional name, and mobile number.
        claims: Verified Firebase authentication claims containing the user's 
            UID, email, and optional display name.
        users: Repository used to retrieve and create user profiles and manage 
            registration locks.

    Returns:
        RegisterResult: The registered user profile and a boolean indicating
            whether a new profile was created. Returns ``created=False`` if
            the user was already registered.

    Raises:
        HTTPException: 409 if username or reg_no is taken; the API layer maps
        ``RegistrationConflict`` to the appropriate error response.
    """
    user = users.get_user(claims.uid)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="user_not_found",
        )

    if user.username is not None and user.mobile_no is not None:
        return RegisterResult(user=user, created=False)

    # Claim the username and complete the profile in one transaction, so a
    # user never ends up holding a username lock their profile doesn't use.
    db: Database = users.db
    lock_pk = f"{USERNAME_LOCK_PREFIX}{payload.username}"
    now = datetime.now(timezone.utc)
    try:
        db.transact_write([
            TransactPut(
                {db.PK: lock_pk, db.SK: LOCK_SK, "item": claims.uid, "created_at": now},
                condition=Attr(db.PK).not_exists() | Attr("item").eq(claims.uid),
            ),
            TransactUpdate(
                f"{UsersRepository.PK_PREFIX}{user.id}",
                UsersRepository.PROFILE_SK,
                {"username": payload.username, "mobile_no": payload.mobile_no, "last_modified_at": now},
                # Only a profile without a username (or with this one, from an
                # earlier partial registration) may take it.
                condition=Attr(db.PK).exists() & (
                    Attr("username").not_exists()
                    | Attr("username").attribute_type("NULL")
                    | Attr("username").eq(payload.username)
                ),
            ),
        ])
    except ConditionFailedError as exc:
        existing = users.get_user(claims.uid)
        if existing is not None and existing.username is not None and existing.mobile_no is not None:
            return RegisterResult(user=existing, created=False)
        if exc.reasons and exc.reasons[0] == "ConditionalCheckFailed":
            raise RegistrationConflict("username_taken") from exc
        raise RegistrationConflict("already_registered") from exc

    return RegisterResult(user=users.get_user(user.id), created=True)
