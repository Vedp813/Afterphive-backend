from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, Header, HTTPException, status

from common.util.jwt_auth import decode_jwt_token
from config.db.mongo_db import deleted_users_collection, users_collection
from service.v1.auth.constants.constants import HEADERS, MOJOAUTH_BASE_URL, MOJOAUTH_KEY

DELETED_USER_IDS: set[str] = set()


async def is_user_deleted(uid: Optional[str]) -> bool:
    clean = (uid or "").strip()
    if not clean:
        return False
    if clean in DELETED_USER_IDS:
        return True
    doc = await deleted_users_collection.find_one({"id": clean})
    if doc:
        DELETED_USER_IDS.add(clean)
        return True
    return False


async def verify_auth_token(
    authorization: str = Header(..., alias="Authorization"),
) -> Dict[str, Any]:
    """
    Verify AfterPhive JWT access token (100% free built-in auth),
    with automatic fallback to MojoAuth if MOJO_AUTH_API_KEY is configured.
    """
    if not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authorization header format. Expected 'Bearer <token>'.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token: str = authorization.split(" ", 1)[1].strip()

    # 1) Try built-in AfterPhive HS256 JWT first
    try:
        payload = decode_jwt_token(token, expected_type="access")
        return payload
    except ValueError as jwt_err:
        if not MOJOAUTH_KEY:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid or expired token: {jwt_err}",
                headers={"WWW-Authenticate": "Bearer"},
            )

    # 2) Optional fallback to MojoAuth when configured
    url: str = f"{MOJOAUTH_BASE_URL}/token/verify"
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.post(
                url,
                headers={
                    "x-api-key": HEADERS["x-api-key"],
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
            )
    except httpx.RequestError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service unavailable.",
        )

    if response.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token verification failed.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    data: Dict[str, Any] = response.json()
    if not data.get("isValid") or not data.get("user"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return data["user"]


async def get_current_user(
    token_payload: Dict[str, Any] = Depends(verify_auth_token),
) -> Dict[str, Any]:
    """Fetch the authenticated user document from MongoDB / in-memory store."""
    user_id = token_payload.get("sub")
    if user_id and await is_user_deleted(str(user_id)):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account has been deleted.",
        )
    email = (token_payload.get("email") or token_payload.get("identifier") or "").strip().lower()

    user: Optional[Dict[str, Any]] = None
    if user_id:
        user = await users_collection.find_one({"id": str(user_id)})
        if not user:
            user = await users_collection.find_one({"_id": str(user_id)})
    # Only fall back to email lookup for legacy third-party MojoAuth payloads, NEVER for AfterPhive sub-bound JWTs!
    if not user and email and token_payload.get("iss") != "afterphive":
        user = await users_collection.find_one({"email": email})

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user record not found.",
        )

    if user.get("moderation_hidden"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account suspended due to community safety reports.",
        )

    if token_payload.get("iss") == "afterphive":
        tok_ver = int(token_payload.get("ver") or 0)
        user_ver = int(user.get("token_version") or 0)
        if tok_ver != user_ver:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired after password change. Please sign in again.",
            )

    return user


async def verify_ws_token(token: str) -> Optional[Dict[str, Any]]:
    """Validate JWT token passed on WebSocket handshake query string."""
    if not token:
        return None
    try:
        payload = decode_jwt_token(token, expected_type="access")
    except ValueError:
        return None

    user_id = payload.get("sub")
    if not user_id or await is_user_deleted(str(user_id)):
        return None
    user = await users_collection.find_one({"id": str(user_id)})
    if not user or user.get("moderation_hidden"):
        return None
    if int(payload.get("ver") or 0) != int(user.get("token_version") or 0):
        return None
    return user


async def get_optional_current_user(
    authorization: Optional[str] = Header(default=None, alias="Authorization"),
) -> Optional[Dict[str, Any]]:
    """Return authenticated user if a valid Bearer token is present (used for seamless Guest-to-Account upgrades)."""
    if not authorization or not authorization.startswith("Bearer "):
        return None
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        return None
    try:
        payload = decode_jwt_token(token, expected_type="access")
    except ValueError:
        return None
    uid = payload.get("sub")
    if not uid or await is_user_deleted(str(uid)):
        return None
    user = await users_collection.find_one({"id": str(uid)})
    if not user or user.get("moderation_hidden"):
        return None
    if int(payload.get("ver") or 0) != int(user.get("token_version") or 0):
        return None
    return user
