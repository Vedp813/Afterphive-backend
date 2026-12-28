import httpx
from typing import Dict, Optional
from pydantic import BaseModel, Field
from config.log.logger import logger
from service.v1.auth.constants.constants import MOJOAUTH_BASE_URL, HEADERS


# -------------------------------
# Request / Response Models
# -------------------------------

class ResendOTPRequest(BaseModel):
    """
    Request model for resending OTP using state_id.
    """
    state_id: str = Field(..., description="State ID returned from previous send_otp")


class ResendOTPResponse(BaseModel):
    """
    Response model for resending OTP containing state_id or error message.
    """
    state_id: Optional[str] = Field("", description="State ID returned by MojoAuth")
    error: Optional[str] = Field("", description="Error message if resending OTP fails")


# -------------------------------
# Service Function
# -------------------------------

async def resend_otp(state_id: str) -> ResendOTPResponse:
    """
    Resend OTP for the given state_id using MojoAuth.

    Args:
        state_id (str): The state_id from previous send_otp response

    Returns:
        ResendOTPResponse: Contains state_id or error message
    """
    payload = {"state_id": state_id.strip()}
    url = f"{MOJOAUTH_BASE_URL}/users/emailotp/resend"

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers={"x-api-key": HEADERS["x-api-key"], "Content-Type": "application/json"}
            )

        logger.info(f"Resend OTP request for state_id={state_id} | Status={response.status_code}")

        if response.status_code != 200:
            return ResendOTPResponse(
                state_id="",
                error=f"Failed to resend OTP: {response.status_code} {response.text}"
            )

        # Ensure response is JSON
        if not response.headers.get("content-type", "").startswith("application/json"):
            logger.error(f"Non-JSON response from MojoAuth for state_id={state_id}")
            return ResendOTPResponse(state_id="", error="Non-JSON response from MojoAuth")

        data: Dict = response.json()

        new_state_id = data.get("state_id", "")

        if not new_state_id:
            return ResendOTPResponse(state_id="", error="MojoAuth did not return state_id")

        return ResendOTPResponse(state_id=str(new_state_id), error="")

    except httpx.RequestError as e:
        logger.exception(f"HTTP request failed for resend_otp | state_id={state_id} | error={e}")
        return ResendOTPResponse(state_id="", error="Failed to resend OTP due to network error")

    except Exception as e:
        logger.exception(f"Unexpected error in resend_otp | state_id={state_id} | error={e}")
        return ResendOTPResponse(state_id="", error="Internal Server Error")
