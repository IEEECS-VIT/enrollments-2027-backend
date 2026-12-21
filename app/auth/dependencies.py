from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.auth.firebase import (
    FirebaseConfigurationError,
    TokenVerificationError,
    TokenVerificationUnavailable,
    verify_id_token,
)
from app.config import Settings, get_settings
from app.db.models import User
from app.db.repository import UsersRepository
from app.dependencies import get_users_repository
from app.rate_limit import RATE_LIMITED

bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class FirebaseClaims:
    """
    Subset of verified Firebase token claims used by the application
    """
    uid: str
    email: str
    name: str | None
    picture: str | None
    sign_in_provider: str


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_token_claims(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FirebaseClaims:
    """
    Verify the bearer ID token and enforce the sign-in policy

    Policy, in order:
        1. Token must be present and structurally valid.
        2. Sign-in provider must be Google.
        3. Email must be verified.
        4. Email domain must be in ``ALLOWED_EMAIL_DOMAINS``.
        5. The account must be within ``RATE_LIMIT_USER_PER_MINUTE``.
        6. The Firebase account must not be disabled, deleted or revoked
           (checked last, as it may need a call to Firebase).

    Raises:
        HTTPException: 401 for a missing/invalid/expired/revoked token;
            403 for a non-Google provider, unverified email, or disallowed
            domain; 429 with ``Retry-After`` over the per-account rate
            limit; 503 if Firebase cannot be reached or is misconfigured.
    """
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise _unauthorized("missing_token")

    def enforce_policy(decoded: dict) -> None:
        # Runs before the Firebase account lookup; see verify_id_token.
        firebase_claim = decoded.get("firebase") or {}
        if firebase_claim.get("sign_in_provider") != "google.com":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="google_sign_in_required",
            )

        email = decoded.get("email")
        if not email or decoded.get("email_verified") is not True:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="email_not_verified",
            )

        domain = email.rsplit("@", 1)[-1].lower()
        if domain not in settings.allowed_email_domain_list:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="email_domain_not_allowed",
            )

        # Per-account limit, also before the account lookup so a flood from
        # one account never reaches Firebase.
        limiter = getattr(request.app.state, "user_rate_limiter", None)
        if settings.rate_limit_enabled and limiter is not None:
            retry_after = limiter.hit(f"user:{decoded['uid']}", settings.rate_limit_user_per_minute)
            if retry_after is not None:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=RATE_LIMITED,
                    headers={"Retry-After": str(retry_after)},
                )

    try:
        decoded = verify_id_token(credentials.credentials, policy=enforce_policy)
    except TokenVerificationError as exc:
        raise _unauthorized("invalid_token") from exc
    except TokenVerificationUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="auth_unavailable",
        ) from exc
    except FirebaseConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="auth_unavailable",
        ) from exc

    email = decoded["email"]
    provider = decoded["firebase"]["sign_in_provider"]

    return FirebaseClaims(
        uid=decoded["uid"],
        email=email,
        name=decoded.get("name"),
        picture=decoded.get("picture"),
        sign_in_provider=provider,
    )


def get_current_user(
    claims: Annotated[FirebaseClaims, Depends(get_token_claims)],
    users: Annotated[UsersRepository, Depends(get_users_repository)],
) -> User:
    """
    Return the fully onboarded user for a verified token

    Raises:
        HTTPException: 403 with ``not_listed`` if the user is not preloaded in
            the database, or 403 with ``registration_required`` if onboarding
            (``username`` and ``mobile_no``) has not been completed yet.
    """
    user = users.get_user(claims.uid)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="not_listed",
        )
    if user.username is None or user.mobile_no is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="registration_required",
        )
    return user
