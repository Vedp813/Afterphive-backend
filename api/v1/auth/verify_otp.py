import inspect
from fastapi import APIRouter
from service.v1.auth import verify_otp as verify_otp_service
from common.util.rate_limiter import rate_limiter

router = APIRouter(prefix="/otp", tags=["OTP"])


@router.post("/verify", response_model=verify_otp_service.VerifyOTPResponse)
async def verify_otp(request: verify_otp_service.VerifyOTPRequest):
    """
    Verify OTP using state_id and OTP code.

    Request JSON:
    {
        "state_id": "<state_id_from_send_otp>",
        "otp": "<otp_received>"
    }

    Rate-limited to max 10 attempts per state_id per 5 minutes.
    """
    # Rate limiting
    await rate_limiter(
        uid=request.state_id,
        func_name=inspect.currentframe().f_code.co_name,
        max_requests=10,
        time_window=300
    )

    # Call service layer
    tokens = await verify_otp_service.verify_otp(request.state_id, request.otp)
    return tokens
