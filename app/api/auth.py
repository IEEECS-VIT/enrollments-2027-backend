from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.auth.dependencies import FirebaseClaims, get_token_claims
from app.auth.schemas import LoginResponse, RegisterRequest
from app.auth.service import RegistrationConflict, login, register_user
from app.db.repository import UsersRepository
from app.dependencies import get_users_repository

router = APIRouter(prefix="/auth", tags=["auth"])

@router.post("/login", response_model=LoginResponse, summary="Sign in with Google")
def login_endpoint(
    claims: FirebaseClaims = Depends(get_token_claims),
    users: UsersRepository = Depends(get_users_repository),
) -> LoginResponse:
    """
    Authenticate a user using their Firebase ID token and resolve their profile.

    Args:
        claims (FirebaseClaims): Verified claims extracted from the Firebase
            ID token.
        users (UsersRepository): Repository responsible for retrieving user
            records from the database.

    Returns:
        LoginResponse: The authentication result containing the user's
            registration status and profile information, if available.

    Raises:
        HTTPException (401): If the authentication token is missing, invalid,
            expired, or revoked.
        HTTPException (403): If the user did not authenticate using Google,
            their email is unverified, or their email domain is not allowed.

    Response Status:
        200: Authentication successful. The response contains one of two
            possible statuses:
            - "registered": An existing user profile was found.
            - "registration_required": No existing profile was found. The
              response includes available profile information to prefill
              the frontend onboarding form.
        401: Authentication failed due to an invalid or missing token.
        403: Authentication was successful, but the user does not satisfy
            the application's access requirements ("not_listed").

    """
    return login(claims, users)

@router.post("/register", response_model=LoginResponse, summary="Complete first-time registration")
def register_endpoint(
    payload: RegisterRequest,
    claims: FirebaseClaims = Depends(get_token_claims),
    users: UsersRepository = Depends(get_users_repository),
) -> LoginResponse:
    """
    Complete an existing user's profile by taking in username and mobile_no. 

    Args:
        payload (RegisterRequest): Registration details supplied by the user.
            Includes:
            - username (str): Desired username.
            - mobile_no (str): User's mobile number.
            - name (str, optional): User's name.

        claims (FirebaseClaims): Verified claims extracted from the Firebase
            ID token. Used to obtain the user's email and Firebase UID.

        users (UsersRepository): Repository responsible for creating and
            retrieving user records from the database.

    Returns:
        LoginResponse: Registration result with status "registered" and
            the newly created or existing user profile.

    Raises:
        HTTPException (401): If the authentication token is missing, invalid,
            expired, or revoked.
        HTTPException (403): If the user does not satisfy the application's
            authentication or access requirements.
        HTTPException (409): If the supplied username or registration number
            is already associated with another user. The response detail
            identifies the conflicting field ("username_taken" or
            "reg_no_taken").

    Response Status:
        201 / 200: Registration completed successfully, or the user profile
            already exists.
        409: Registration conflict caused by an existing username or
            registration number.
    """
    try:
        result = register_user(payload, claims, users)
    except RegistrationConflict as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(e),
        ) from e

    return LoginResponse(status="registered", user=result.user)

@router.get("/me", response_model=LoginResponse, summary="Get current user")
def me_endpoint(
    claims: FirebaseClaims = Depends(get_token_claims),
    users: UsersRepository = Depends(get_users_repository),
) -> LoginResponse:
    """Return the current user's profile
    
    Args:
        claims (FirebaseClaims): Verified claims extracted from the Firebase
            ID token. Used to identify the currently authenticated user.

        users (UsersRepository): Repository responsible for retrieving
            user records from the database.

    Returns:
        LoginResponse: Authentication result containing the user's
            registration status and profile information, if available.

    Raises:
        HTTPException (401): If the authentication token is missing, invalid,
            expired, or revoked.
        HTTPException (403): If the user has not completed registration.
            The response detail is "registration_required".

    Response Status:
        200: User is authenticated and their application profile exists.
        401: Authentication failed due to an invalid or missing token.
        403: User is authenticated but has not completed registration.
    """
    return login(claims, users)
