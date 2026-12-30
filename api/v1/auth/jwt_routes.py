import os
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Request, status

from common.util.rate_limiter import rate_limiter
from common.util.verify_user import get_current_user, get_optional_current_user
from service.v1.auth import jwt_service
from service.v1.hobbies.catalog import serialize_user

router = APIRouter(tags=["Auth"])
_IS_PRODUCTION = (os.getenv("ENVIRONMENT") or "development").strip().lower() == "production"


def _client_ip(request: Request) -> str:
    peer = (request.client.host if request.client else "unknown") or "unknown"
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        rightmost = xff.rsplit(",", 1)[-1].strip()
        if rightmost:
            return rightmost
    return peer


def _should_rate_limit_ip(request: Request) -> bool:
    if _IS_PRODUCTION:
        return True
    has_xff = bool((request.headers.get("x-forwarded-for") or "").strip())
    peer = (request.client.host if request.client else "") or ""
    return has_xff or peer not in ("testclient", "127.0.0.1", "localhost", "::1")


@router.post(
    "/register",
    response_model=jwt_service.AuthTokensResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a free AfterPhive account with Email & Password (or upgrade a Guest session in-place)",
)
async def register_email(
    req: jwt_service.RegisterEmailRequest,
    request: Request,
    current_opt: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    if _should_rate_limit_ip(request):
        await rate_limiter(
            uid=_client_ip(request),
            func_name="register_ip",
            time_window=60,
            max_requests=12,
        )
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
    request: Request,
    current_opt: Optional[Dict[str, Any]] = Depends(get_optional_current_user),
):
    await rate_limiter(
        uid=_client_ip(request),
        func_name="firebase_login",
        time_window=60,
        max_requests=20,
    )
    return await jwt_service.login_with_firebase_token(req, guest_user=current_opt)


@router.post(
    "/guest",
    response_model=jwt_service.AuthTokensResponse,
    status_code=status.HTTP_201_CREATED,
    summary="1-tap Guest account for instant exploration",
)
async def guest_login(req: jwt_service.GuestLoginRequest, request: Request):
    await rate_limiter(
        uid=_client_ip(request),
        func_name="guest_login",
        time_window=60,
        max_requests=15,
    )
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


@router.post("/forgot-password", summary="Request a 6-digit password reset code")
async def forgot_password(req: jwt_service.ForgotPasswordRequest):
    await rate_limiter(
        uid=str(req.email).lower(),
        func_name="forgot_password",
        time_window=300,
        max_requests=5,
    )
    return await jwt_service.request_password_reset(req)


@router.post(
    "/reset-password",
    response_model=jwt_service.AuthTokensResponse,
    summary="Reset password with 6-digit code and sign in",
)
async def reset_password(req: jwt_service.ResetPasswordRequest):
    await rate_limiter(
        uid=str(req.email).lower(),
        func_name="reset_password",
        time_window=300,
        max_requests=8,
    )
    return await jwt_service.confirm_password_reset(req)


@router.delete("/account", summary="Permanently delete user account and associated personal data")
async def delete_account(current_user: Dict[str, Any] = Depends(get_current_user)):
    return await jwt_service.delete_my_account(current_user)
