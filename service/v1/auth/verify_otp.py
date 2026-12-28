import httpx
from typing import Dict, Optional
from pydantic import BaseModel, Field
from config.log.logger import logger
from service.v1.auth.constants.constants import MOJOAUTH_BASE_URL, HEADERS


class VerifyOTPRequest(BaseModel):
    """
    Request model for OTP verification containing state_id and otp.
    """
    state_id: str = Field(..., description="State ID returned from send_otp API")
    otp: str = Field(..., description="OTP code received by the user")


class VerifyOTPResponse(BaseModel):
    """
    Response model for OTP verification containing tokens or error message.
    """
    access_token: Optional[str] = Field("", description="Access token from MojoAuth")
    id_token: Optional[str] = Field("", description="ID token from MojoAuth")
    refresh_token: Optional[str] = Field("", description="Refresh token from MojoAuth")
    error: Optional[str] = Field("", description="Error message if verification fails")


async def verify_otp(state_id: str, otp: str) -> VerifyOTPResponse:
    """
    Verify an email OTP using MojoAuth API and return only tokens.

    Args:
        state_id (str): The state_id from send_otp response
        otp (str): The OTP code received by the user

    Returns:
        VerifyOTPResponse: Tokens or error message
    """
    payload = {"state_id": state_id, "otp": otp}
    url = f"{MOJOAUTH_BASE_URL}/users/emailotp/verify"

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(url, data=payload, headers=HEADERS)

        logger.info(f"Verify OTP request for state_id={state_id} | Status={response.status_code}")

        # MojoAuth failed
        if response.status_code != 200:
            return VerifyOTPResponse(access_token="",
                                     id_token="",
                                     refresh_token="",
                                     error=f"OTP verification failed with status {response.status_code}: {response.text}")

        data: Dict = response.json()
        # Extract tokens safely
        oauth = data.get("oauth")
        if not oauth:
            return VerifyOTPResponse(
                access_token="",
                id_token="",
                refresh_token="",
                error="No OAuth tokens returned from MojoAuth")

        access_token = oauth.get("access_token")
        id_token = oauth.get("id_token")
        refresh_token = oauth.get("refresh_token")

        if not all([access_token, id_token, refresh_token]):
            return VerifyOTPResponse(
                access_token="",
                id_token="",
                refresh_token="",
                error="Incomplete tokens received from MojoAuth")

        return VerifyOTPResponse(
            access_token=str(access_token),
            id_token=str(id_token),
            refresh_token=str(refresh_token),
            error=""
        )

    except httpx.RequestError as e:
        logger.exception(f"HTTP request failed for verify_otp | state_id={state_id}, error={e}")
        return VerifyOTPResponse(
            access_token="",
            id_token="",
            refresh_token="",
            error="Failed to verify OTP due to network error")

    except Exception as e:
        logger.exception(f"Unexpected error in verify_otp | state_id={state_id}, error ={e}")
        return VerifyOTPResponse(
            access_token="",
            id_token="",
            refresh_token="",
            error="Internal Server Error")
