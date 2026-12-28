# ==========================================================
# service/v1/auth/login.py
# ==========================================================

from typing import Optional, Dict, Any
from bson import ObjectId
from pydantic import BaseModel, Field

from config.log.logger import logger
from common.util.mechanical_retry import retry_operation
from service.v1.auth.util.register_user import (
    register_user_and_membership_atomic,
)


# ==========================================================
# Response Models
# ==========================================================

class VerifiedUser(BaseModel):
    identifier: Optional[str] = Field(default=None)
    auth_type: Optional[str] = None
    token_type: Optional[str] = None
    aud: Optional[str] = None
    exp: Optional[int] = None
    jti: Optional[str] = None
    iat: Optional[int] = None
    iss: Optional[str] = None
    nbf: Optional[int] = None


class VerifyTokenResponse(BaseModel):
    user_id: Optional[str] = None
    is_valid_user: bool
    error: Optional[str] = None


# ==========================================================
# Main Service Function
# ==========================================================

async def complete_login(
    user_payload: Dict[str, Any],
) -> VerifyTokenResponse:

    try:
        verified_user = VerifiedUser(**user_payload)
        email: Optional[str] = verified_user.identifier

        if not email:
            return VerifyTokenResponse(
                is_valid_user=False,
                error="Email not present in token",
            )

        user_id: ObjectId = await retry_operation(
            lambda: register_user_and_membership_atomic(email),
            retries=3,
            base_interval=0.2,
        )

        return VerifyTokenResponse(
            is_valid_user=True,
            user_id=str(user_id),
        )

    except Exception as exc:
        logger.exception("Login DB operation failed: %s", str(exc))
        return VerifyTokenResponse(
            is_valid_user=False,
            error="Internal authentication error",
        )