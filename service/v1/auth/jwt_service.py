import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from common.util.jwt_auth import (
    create_jwt_token,
    decode_jwt_token,
    hash_password,
    verify_password,
)
from config.db.mongo_db import users_collection
from service.v1.hobbies.catalog import emoji_for_hobby, serialize_user


class RegisterEmailRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    name: str = Field(..., min_length=1, max_length=60)
    city: Optional[str] = Field(default="Bengaluru")
    bio: Optional[str] = Field(default="")
    hobbies: List[str] = Field(default_factory=list)
    skill_level: Optional[str] = Field(default="Casual / Just for Fun")
    availability: List[str] = Field(default_factory=lambda: ["Weekday Evenings (5–9 PM)"])
    avatar_emoji: Optional[str] = None
    avatar_color: Optional[str] = Field(default="#2EE59D")


class EmailLoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=1, max_length=128)


class GuestLoginRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=60)
    city: Optional[str] = Field(default="Bengaluru")
    hobbies: List[str] = Field(default_factory=list)


class JwtRefreshRequest(BaseModel):
    refresh_token: str


class AuthTokensResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: Dict[str, Any]


def _clean_hobbies(raw: List[str]) -> List[str]:
    seen = set()
    cleaned: List[str] = []
    for item in raw:
        val = (item or "").strip()
        if val and val.lower() not in seen:
            seen.add(val.lower())
            cleaned.append(val[:40])
    return cleaned[:20]


def _issue_auth_response(user_doc: Dict[str, Any]) -> AuthTokensResponse:
    uid = str(user_doc["id"])
    email = str(user_doc.get("email") or f"{uid}@guest.afterphive.app")
    return AuthTokensResponse(
        access_token=create_jwt_token(uid, email, token_type="access"),
        refresh_token=create_jwt_token(uid, email, token_type="refresh"),
        user=serialize_user(user_doc, include_private=True),
    )


async def register_with_email(req: RegisterEmailRequest) -> AuthTokensResponse:
    email = str(req.email).strip().lower()
    existing = await users_collection.find_one({"email": email})
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists. Please sign in instead.",
        )

    uid = uuid.uuid4().hex[:24]
    hobbies = _clean_hobbies(req.hobbies)
    now_iso = datetime.now(timezone.utc).isoformat()
    avatar_emoji = (req.avatar_emoji or "").strip() or (
        emoji_for_hobby(hobbies[0]) if hobbies else "⚡"
    )

    user_doc: Dict[str, Any] = {
        "_id": uid,
        "id": uid,
        "email": email,
        "password_hash": hash_password(req.password),
        "name": req.name.strip(),
        "bio": (req.bio or "").strip(),
        "city": (req.city or "Nearby").strip() or "Nearby",
        "hobbies": hobbies,
        "skill_level": (req.skill_level or "Casual / Just for Fun").strip(),
        "availability": req.availability or ["Weekday Evenings (5–9 PM)"],
        "looking_for": ["1-on-1 Buddy", "Group Squads"],
        "avatar_emoji": avatar_emoji,
        "avatar_color": (req.avatar_color or "#2EE59D").strip(),
        "onboarding_completed": len(hobbies) > 0,
        "is_guest": False,
        "is_demo": False,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await users_collection.insert_one(user_doc)
    return _issue_auth_response(user_doc)


async def login_with_email(req: EmailLoginRequest) -> AuthTokensResponse:
    email = str(req.email).strip().lower()
    user = await users_collection.find_one({"email": email})
    if not user or not verify_password(req.password, user.get("password_hash")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if "id" not in user:
        user["id"] = str(user["_id"])
        await users_collection.update_one({"_id": user["_id"]}, {"$set": {"id": user["id"]}})
    return _issue_auth_response(user)


async def login_as_guest(req: GuestLoginRequest) -> AuthTokensResponse:
    uid = uuid.uuid4().hex[:24]
    short_tag = uid[:4].upper()
    name = (req.name or "").strip() or f"Player {short_tag}"
    email = f"guest_{uid[:10]}@guest.afterphive.app"
    hobbies = _clean_hobbies(req.hobbies)
    now_iso = datetime.now(timezone.utc).isoformat()

    user_doc: Dict[str, Any] = {
        "_id": uid,
        "id": uid,
        "email": email,
        "password_hash": "",
        "name": name,
        "bio": "Down for evening sports, walks & spontaneous hangouts after 5!",
        "city": (req.city or "Bengaluru").strip() or "Bengaluru",
        "hobbies": hobbies,
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "looking_for": ["1-on-1 Buddy", "Group Squads"],
        "avatar_emoji": emoji_for_hobby(hobbies[0]) if hobbies else "⚡",
        "avatar_color": "#2EE59D",
        "onboarding_completed": len(hobbies) > 0,
        "is_guest": True,
        "is_demo": False,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await users_collection.insert_one(user_doc)
    return _issue_auth_response(user_doc)


async def refresh_jwt_tokens(req: JwtRefreshRequest) -> AuthTokensResponse:
    try:
        payload = decode_jwt_token(req.refresh_token, expected_type="refresh")
        uid = str(payload.get("sub") or "")
        if not uid:
            raise ValueError("Missing subject")
    except ValueError as err:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid or expired refresh token: {err}",
        )

    user = await users_collection.find_one({"id": uid})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found.",
        )
    return _issue_auth_response(user)
