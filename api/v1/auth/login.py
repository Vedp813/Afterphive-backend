# ==========================================================
# router/login.py
# ==========================================================

from fastapi import APIRouter, Depends
from typing import Dict, Any

from service.v1.auth import login as token_service
from common.util.verify_user import verify_auth_token

router = APIRouter(prefix="/login", tags=["Auth"])


@router.post(
    "",
    response_model=token_service.VerifyTokenResponse,
    summary="Login/Registration user via validated access token",
)
async def login_user(
        user_data: Dict[str, Any] = Depends(verify_auth_token),
) -> token_service.VerifyTokenResponse:
    """
    Authenticates a user using a validated Bearer token.

    Flow:
        1. Token is validated via dependency.
        2. If valid, user registration + membership creation
           is performed atomically (if first login).
        3. Returns minimal login response.

    Requires:
        Authorization: Bearer <access_token>
    """
    return await token_service.complete_login(user_data)
