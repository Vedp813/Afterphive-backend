from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, status

from common.util.rate_limiter import rate_limiter
from common.util.verify_user import get_current_user, get_optional_current_user
from service.v1.auth import jwt_service
from service.v1.hobbies.catalog import serialize_user

router = APIRouter(tags=["Auth"])


@router.post(
    "/register",
    response_model=jwt_service.AuthTokensResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a free AfterPhive account with Email & Password (or upgrade a Guest session in-place)",
)
async def register_email(
    req: jwt_service.RegisterEmailRequest,
    current_opt: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    await rate_limiter(
        uid=str(req.email).lower(),
        func_name="register_email",
        time_window=60,
        max_requests=10,
    )
    return await jwt_service.register_with_email(req, guest_user=current_opt)


@router.post(
    "/email-login",
    response_model=jwt_service.AuthTokensResponse,
    summary="Sign in with Email & Password",
)
async def email_login(
    req: jwt_service.EmailLoginRequest,
    current_opt: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    await rate_limiter(
        uid=str(req.email).lower(),
        func_name="email_login",
        time_window=60,
        max_requests=15,
    )
    return await jwt_service.login_with_email(req, guest_user=current_opt)


@router.post(
    "/firebase",
    response_model=jwt_service.AuthTokensResponse,
    summary="Sign in or Register with Firebase ID Token (or upgrade a Guest session in-place)",
)
async def firebase_login(
    req: jwt_service.FirebaseLoginRequest,
    current_opt: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    return await jwt_service.login_with_firebase_token(req, guest_user=current_opt)


@router.post(
    "/guest",
    response_model=jwt_service.AuthTokensResponse,
    status_code=status.HTTP_201_CREATED,
    summary="1-tap Guest account for instant exploration",
)
async def guest_login(req: jwt_service.GuestLoginRequest):
    return await jwt_service.login_as_guest(req)


@router.post(
    "/token/refresh-jwt",
    response_model=jwt_service.AuthTokensResponse,
    summary="Refresh AfterPhive JWT tokens",
)
async def refresh_jwt(req: jwt_service.JwtRefreshRequest):
    return await jwt_service.refresh_jwt_tokens(req)


@router.get("/me", summary="Get currently authenticated user profile")
async def get_me(current_user: Dict[str, Any] = Depends(get_current_user)):
    return serialize_user(current_user, include_private=True)
