import inspect
from fastapi import APIRouter
from service.v1.auth import send_otp as send_otp_service
from common.util.rate_limiter import rate_limiter

router = APIRouter(prefix="/otp", tags=["OTP"])


@router.post("/send", response_model=send_otp_service.SendOTPResponse)
async def send_otp(request: send_otp_service.SendOTPRequest):
    """
    Send OTP to the provided email address.

    Request JSON:
    {
        "email": "<recipient_email>"
    }

    Rate-limited to max 5 OTP requests per email per minute.
    """
    email = str(request.email)
    # Rate limiting
    await rate_limiter(
        uid=email,
        func_name=inspect.currentframe().f_code.co_name,
        max_requests=5,
        time_window=60
    )

    # Delegate logic to service
    return await send_otp_service.send_otp(email)
