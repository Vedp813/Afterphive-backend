import inspect
from fastapi import APIRouter
from service.v1.auth import resend_otp as resend_otp_service
from common.util.rate_limiter import rate_limiter

router = APIRouter(prefix="/otp", tags=["OTP"])


@router.post("/resend", response_model=resend_otp_service.ResendOTPResponse)
async def resend_otp(request: resend_otp_service.ResendOTPRequest):
    """
    Resend OTP to the email using state_id from previous send_otp call.

    Request JSON:
    {
        "state_id": "<state_id_from_send_otp>"
    }

    Rate-limited to max 5 OTP resend requests per state_id per minute.
    """
    state_id = str(request.state_id)

    # Rate limiting
    await rate_limiter(
        uid=state_id,
        func_name=inspect.currentframe().f_code.co_name,
        max_requests=5,
        time_window=60
    )

    # Delegate logic to service
    return await resend_otp_service.resend_otp(state_id)
