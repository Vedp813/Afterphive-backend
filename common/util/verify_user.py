from typing import Any, Dict, Optional

import httpx
from fastapi import Depends, Header, HTTPException, status

from datetime import datetime, timezone
from common.util.jwt_auth import decode_jwt_token
from config.db.mongo_db import USING_MONGODB, users_collection
from service.v1.auth.constants.constants import HEADERS, MOJOAUTH_BASE_URL, MOJOAUTH_KEY

DELETED_USER_IDS: set[str] = set()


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
    if user_id and str(user_id) in DELETED_USER_IDS:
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
    if not user and email:
        user = await users_collection.find_one({"email": email})

    if not user and not USING_MONGODB and user_id:
        # In local zero-config in-memory dev mode, seamlessly rehydrate valid signed JWT sessions after server reloads
        now_iso = datetime.now(timezone.utc).isoformat()
        is_guest = email.endswith("@guest.afterphive.app")
        display_name = (
            f"Player {str(user_id)[:4].upper()}"
            if is_guest
            else (email.split("@")[0].replace(".", " ").title() or "Member")
        )
        rehydrated: Dict[str, Any] = {
            "_id": str(user_id),
            "id": str(user_id),
            "email": email or f"{user_id}@guest.afterphive.app",
            "password_hash": "",
            "name": display_name,
            "bio": "Down for evening sports, walks & spontaneous hangouts after 5!",
            "city": "Bengaluru",
            "hobbies": ["Badminton", "Evening Walk"],
            "skill_level": "Casual / Just for Fun",
            "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
            "looking_for": ["1-on-1 Buddy", "Group Squads"],
            "avatar_emoji": "🏸",
            "avatar_color": "#FF6B4A",
            "onboarding_completed": True,
            "is_guest": is_guest,
            "is_demo": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        await users_collection.insert_one(rehydrated)
        return rehydrated

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated user record not found.",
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
    if not user_id:
        return None
    user = await users_collection.find_one({"id": str(user_id)})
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
    if not uid:
        return None
    return await users_collection.find_one({"id": str(uid)})
