import httpx
from typing import Dict, Optional
from pydantic import BaseModel, Field
from config.log.logger import logger
from service.v1.auth.constants.constants import MOJOAUTH_BASE_URL, HEADERS


# -------------------------------
# Request / Response Models
# -------------------------------

class RefreshTokenRequest(BaseModel):
    """
    Request model for refreshing OAuth tokens.
    """
    refresh_token: str = Field(..., description="Refresh token issued by MojoAuth")


class OAuthTokens(BaseModel):
    access_token: Optional[str] = ""
    id_token: Optional[str] = ""
    refresh_token: Optional[str] = ""
    expires_in: Optional[str] = ""
    token_type: Optional[str] = ""


class UserInfo(BaseModel):
    created_at: Optional[str] = ""
    updated_at: Optional[str] = ""
    issuer: Optional[str] = ""
    user_id: Optional[str] = ""
    identifier: Optional[str] = ""


class RefreshTokenResponse(BaseModel):
    authenticated: Optional[bool] = False
    oauth: Optional[OAuthTokens] = OAuthTokens()
    user: Optional[UserInfo] = UserInfo()
    error: Optional[str] = ""


# -------------------------------
# Service Function
# -------------------------------

async def refresh_token(ref_token: str) -> RefreshTokenResponse:
    """
    Refresh OAuth tokens using MojoAuth refresh_token endpoint.
    """
    payload = {"refresh_token": ref_token}
    url = f"{MOJOAUTH_BASE_URL}/token/refresh"

    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                json=payload,
                headers={
                    "x-api-key": HEADERS["x-api-key"],
                    "Content-Type": "application/json"
                }
            )

        logger.info(
            f"Refresh token request | Status={response.status_code}"
        )

        if response.status_code != 200:
            return RefreshTokenResponse(
                authenticated=False,
                error=f"Failed to refresh token: {response.status_code} {response.text}"
            )

        if not response.headers.get("content-type", "").startswith("application/json"):
            logger.error("Non-JSON response from MojoAuth during refresh")
            return RefreshTokenResponse(
                authenticated=False,
                error="Non-JSON response from MojoAuth"
            )

        data: Dict = response.json()

        return RefreshTokenResponse(
            authenticated=data.get("authenticated", False),
            oauth=OAuthTokens(**data.get("oauth", {})),
            user=UserInfo(**data.get("user", {})),
            error=""
        )

    except httpx.RequestError as e:
        logger.exception(f"HTTP request failed in refresh_token | error={e}")
        return RefreshTokenResponse(
            authenticated=False,
            error="Failed to refresh token due to network error"
        )

    except Exception as e:
        logger.exception(f"Unexpected error in refresh_token | error={e}")
        return RefreshTokenResponse(
            authenticated=False,
            error="Internal Server Error"
        )
