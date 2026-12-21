from __future__ import annotations

import json
import logging
from functools import lru_cache

import firebase_admin
from firebase_admin import auth, credentials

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

def verify_id_token(id_token: str) -> dict:
    """
    Verify a Firebase ID token and return its decoded claims

    Args:
        id_token: Raw JWT as sent by the client in Authorization header

    Returns:
        dict: Verified token claims

    Raises:
        TokenVerificationError: If the token is malformed, expired, revoked,
            or belongs to a disabled user
        TokenVerificationUnavailable: If Firebase's signing certificates
            cannot be fetched.
        FirebaseConfigurationError: If the Admin SDK is not configured.
    """
    init_firebase()

    try:
        return auth.verify_id_token(id_token, check_revoked=True)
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

