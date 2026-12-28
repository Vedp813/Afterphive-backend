import httpx
from typing import Dict, Optional
from pydantic import BaseModel, EmailStr, Field
from config.log.logger import logger
from service.v1.auth.constants.constants import MOJOAUTH_BASE_URL, HEADERS


# -------------------------------
# Request / Response Models
# -------------------------------

class SendOTPRequest(BaseModel):
    """
    Request model for sending OTP containing the email address.
    """
    email: EmailStr = Field(..., description="Email address to send OTP to")


class SendOTPResponse(BaseModel):
    """
    Response model for sending OTP containing state_id or error message.
    """
    state_id: Optional[str] = Field("", description="State ID returned by MojoAuth")
    error: Optional[str] = Field("", description="Error message if sending OTP fails")


# -------------------------------
# Service Function
# -------------------------------

async def send_otp(email: str) -> SendOTPResponse:
    """
    Send an OTP to the given email using MojoAuth.

    Args:
        email (str): Email address to send the OTP to.

    Returns:
        SendOTPResponse: Contains state_id, expiry time, or error message.
    """
    payload = {"email": email}
    url = f"{MOJOAUTH_BASE_URL}/users/emailotp"

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers={"x-api-key": HEADERS["x-api-key"], "Content-Type": "application/json"}
            )

        logger.info(f"Sent OTP request for email={email} | Status={response.status_code}")

        if response.status_code != 200:
            return SendOTPResponse(state_id="", error=f"Failed to send OTP: {response.status_code} {response.text}")

        # Ensure response is JSON
        if not response.headers.get("content-type", "").startswith("application/json"):
            logger.error(f"Non-JSON response from MojoAuth for email={email}")
            return SendOTPResponse(state_id="", error="Non-JSON response from MojoAuth")

        data: Dict = response.json()

        # Extract state_id
        state_id = data.get("state_id", "")

        if not state_id:
            return SendOTPResponse(state_id="", error="MojoAuth did not return state_id")

        return SendOTPResponse(
            state_id=str(state_id),
            error=""
        )

    except httpx.RequestError as e:
        logger.exception(f"HTTP request failed for send_otp | email={email} | error={e}")
        return SendOTPResponse(state_id="", error="Failed to send OTP due to network error")

    except Exception as e:
        logger.exception(f"Unexpected error in send_otp | email={email} | error={e}")
        return SendOTPResponse(state_id="", error="Internal Server Error")
