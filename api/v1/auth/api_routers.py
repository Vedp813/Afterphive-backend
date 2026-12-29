import os
from fastapi import APIRouter

from api.v1.auth.jwt_routes import router as jwt_router

api_router = APIRouter(prefix="/auth", tags=["Auth"])

# Free built-in JWT Email/Password, Firebase Google Sign-In, Password Reset & Account Deletion
api_router.include_router(jwt_router)

# Only mount legacy MojoAuth OTP endpoints if MOJO_AUTH_API_KEY is explicitly configured
if (os.getenv("MOJO_AUTH_API_KEY") or "").strip():
    from api.v1.auth.login import router as login_router
    from api.v1.auth.refresh_token_otp import router as refresh_token_router
    from api.v1.auth.resend_otp import router as resend_otp_router
    from api.v1.auth.send_otp import router as send_otp_router
    from api.v1.auth.verify_otp import router as verify_otp_router

    api_router.include_router(send_otp_router)
    api_router.include_router(verify_otp_router)
    api_router.include_router(resend_otp_router)
    api_router.include_router(refresh_token_router)
    api_router.include_router(login_router)
