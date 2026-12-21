from __future__ import annotations

import json
import logging
from collections.abc import Callable
from functools import lru_cache
from threading import Lock
from time import monotonic

import firebase_admin
from firebase_admin import auth, credentials, exceptions

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

class FirebaseError(Exception):
    """Base class for firebase auth failures"""

class FirebaseConfigurationError(FirebaseError):
    """Raised when the Admin SDK is not configured correctly"""

class TokenVerificationError(FirebaseError):
    """Raised when an ID token is missing, malformed, expired, or revoked"""

class TokenVerificationUnavailable(FirebaseError):
    """Raised when Firebase public keys cannot be fetched"""

def _build_credential(settings: Settings) -> credentials.Base:
    """
    Create firebase credentials form Settings
    """
    if settings.firebase_credentials_json:
        try:
            return credentials.Certificate(json.loads(settings.firebase_credentials_json))
        except (ValueError, TypeError) as e:
            raise FirebaseConfigurationError(
                "FIREBASE_CREDENTIALS_JSON is not valid service-account JSON"
            ) from e

    if settings.google_application_credentials:
        return credentials.Certificate(settings.google_application_credentials)

    return credentials.ApplicationDefault()

@lru_cache(maxsize=1)
def init_firebase() -> firebase_admin.App:
    """
    Initialize the Firebase Admin SDK only once
    """
    settings = get_settings()
    if not settings.firebase_project_id:
        raise FirebaseConfigurationError("FIREBASE_PROJECT_ID is not set")

    # Another library (or a previous call) may already have initialized the app.
    if firebase_admin._apps:
        return firebase_admin.get_app()

    app = firebase_admin.initialize_app(
        _build_credential(settings),
        {"projectId": settings.firebase_project_id},
    )
    logger.info("Firebase Admin SDK initialized for project %s", settings.firebase_project_id)
    return app

# uid -> (expires_at, disabled, tokens_valid_after_ms). Bounded so a flood of
# distinct accounts cannot grow it without limit.
_account_state: dict[str, tuple[float, bool, int]] = {}
_account_state_lock = Lock()
_ACCOUNT_STATE_MAX = 20_000


def _account_state_for(uid: str, ttl: int) -> tuple[bool, int]:
    """Return ``(disabled, tokens_valid_after_ms)`` for ``uid``, cached for ``ttl`` seconds.

    Raises:
        TokenVerificationError: If the account no longer exists.
        TokenVerificationUnavailable: If Firebase cannot be reached.
    """
    now = monotonic()
    if ttl > 0:
        with _account_state_lock:
            cached = _account_state.get(uid)
        if cached and cached[0] > now:
            return cached[1], cached[2]

    try:
        user = auth.get_user(uid)
    except auth.UserNotFoundError as e:
        raise TokenVerificationError("Account no longer exists") from e
    except exceptions.FirebaseError as e:
        raise TokenVerificationUnavailable("Unable to reach Firebase Authentication") from e

    state = (now + ttl, bool(user.disabled), int(user.tokens_valid_after_timestamp or 0))
    if ttl > 0:
        with _account_state_lock:
            if len(_account_state) >= _ACCOUNT_STATE_MAX:
                _account_state.clear()
            _account_state[uid] = state
    return state[1], state[2]


def clear_account_state_cache() -> None:
    """Forget cached revocation state, e.g. in tests."""
    with _account_state_lock:
        _account_state.clear()


def verify_id_token(id_token: str, policy: Callable[[dict], None] | None = None) -> dict:
    """
    Verify a Firebase ID token and return its decoded claims

    The signature, expiry, audience and issuer are checked locally on every
    call. Whether the account was disabled or its sessions revoked needs a
    network call to Firebase, so that state is cached per account for
    ``AUTH_REVOCATION_CACHE_SECONDS`` (0 checks on every call).

    Args:
        id_token: Raw JWT as sent by the client in Authorization header
        policy: Optional check on the verified claims, run before the account
            lookup so tokens the app would reject anyway (wrong provider or
            email domain) never cost a call to Firebase. It rejects by raising.

    Returns:
        dict: Verified token claims

    Raises:
        TokenVerificationError: If the token is malformed, expired, revoked,
            or belongs to a disabled or deleted user
        TokenVerificationUnavailable: If Firebase's signing certificates or
            account state cannot be fetched.
        FirebaseConfigurationError: If the Admin SDK is not configured.
    """
    init_firebase()

    try:
        decoded = auth.verify_id_token(id_token, check_revoked=False)
    except (
        auth.InvalidIdTokenError,
        auth.ExpiredIdTokenError,
        auth.RevokedIdTokenError,
        auth.UserDisabledError,
    ) as e:
        raise TokenVerificationError("Invalid or expired authentication token") from e
    except ValueError as e:
        raise TokenVerificationError("Malformed authentication token") from e
    except auth.CertificateFetchError as e:
        raise TokenVerificationUnavailable(
            "Unable to fetch Firebase signing certificates"
        ) from e

    if policy is not None:
        policy(decoded)

    disabled, valid_after_ms = _account_state_for(
        decoded["uid"], get_settings().auth_revocation_cache_seconds
    )
    if disabled:
        raise TokenVerificationError("Account is disabled")
    # Same rule as the Admin SDK's check_revoked: tokens issued before the
    # revocation time are rejected.
    if decoded.get("iat", 0) * 1000 < valid_after_ms:
        raise TokenVerificationError("Authentication token has been revoked")
    return decoded

