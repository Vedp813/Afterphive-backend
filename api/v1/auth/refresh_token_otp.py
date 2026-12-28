import inspect
from fastapi import APIRouter
from service.v1.auth import refresh_token as refresh_token_service
from common.util.rate_limiter import rate_limiter

router = APIRouter(prefix="/token", tags=["Auth"])


@router.post("/refresh", response_model=refresh_token_service.RefreshTokenResponse)
async def refresh_token(request: refresh_token_service.RefreshTokenRequest):
    """
    Refresh OAuth tokens using refresh_token.

    Request JSON:
    {
        "refresh_token": "<refresh_token>"
    }

    Rate-limited to max 10 refresh requests per token per minute.
    """
    token = str(request.refresh_token)

    # Rate limiting
    await rate_limiter(
        uid=token,
        func_name=inspect.currentframe().f_code.co_name,
        max_requests=10,
        time_window=60
    )

    return await refresh_token_service.refresh_token(token)
