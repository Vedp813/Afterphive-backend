import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, EmailStr, Field

from common.util.firebase_verify import verify_firebase_id_token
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


class FirebaseLoginRequest(BaseModel):
    id_token: str = Field(..., min_length=10)
    city: Optional[str] = Field(default="Bengaluru")
    name: Optional[str] = Field(default=None, max_length=60)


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


async def register_with_email(
    req: RegisterEmailRequest,
    guest_user: Optional[Dict[str, Any]] = None,
) -> AuthTokensResponse:
    email = str(req.email).strip().lower()
    existing = await users_collection.find_one({"email": email})
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists. Please sign in instead.",
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    req_hobbies = _clean_hobbies(req.hobbies)

    # Seamless in-place upgrade if the caller is currently browsing as a Guest!
    if guest_user and guest_user.get("is_guest"):
        guest_id = str(guest_user["id"])
        merged_hobbies = req_hobbies or list(guest_user.get("hobbies") or [])
        city_clean = (req.city or "").strip()
        if not city_clean or city_clean == "Bengaluru":
            city_clean = (guest_user.get("city") or req.city or "Bengaluru").strip()
        bio_clean = (req.bio or "").strip() or (guest_user.get("bio") or "")
        avatar_emoji = (req.avatar_emoji or "").strip() or (
            guest_user.get("avatar_emoji")
            or (emoji_for_hobby(merged_hobbies[0]) if merged_hobbies else "⚡")
        )
        updates = {
            "email": email,
            "password_hash": hash_password(req.password),
            "name": req.name.strip(),
            "bio": bio_clean,
            "city": city_clean or "Nearby",
            "hobbies": merged_hobbies,
            "onboarding_completed": bool(guest_user.get("onboarding_completed")) or len(merged_hobbies) > 0,
            "avatar_emoji": avatar_emoji,
            "is_guest": False,
            "updated_at": now_iso,
        }
        await users_collection.update_one({"id": guest_id}, {"$set": updates})
        upgraded = await users_collection.find_one({"id": guest_id})
        return _issue_auth_response(upgraded or {**guest_user, **updates})

    uid = uuid.uuid4().hex[:24]
    hobbies = req_hobbies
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
        "photos": [],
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


async def login_with_email(
    req: EmailLoginRequest,
    guest_user: Optional[Dict[str, Any]] = None,
) -> AuthTokensResponse:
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

    # If logging in from a Guest session and the permanent account had no hobbies yet, carry over Guest hobbies!
    if guest_user and guest_user.get("is_guest") and not (user.get("hobbies") or []) and (guest_user.get("hobbies") or []):
        carry = {
            "hobbies": guest_user["hobbies"],
            "city": guest_user.get("city") or user.get("city") or "Bengaluru",
            "onboarding_completed": True,
        }
        await users_collection.update_one({"id": user["id"]}, {"$set": carry})
        user.update(carry)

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


async def login_with_firebase_token(
    req: FirebaseLoginRequest,
    guest_user: Optional[Dict[str, Any]] = None,
) -> AuthTokensResponse:
    decoded = await verify_firebase_id_token(req.id_token)
    fb_uid = str(decoded.get("user_id") or decoded.get("sub") or "").strip()
    email = str(decoded.get("email") or f"{fb_uid}@firebase.afterphive.app").strip().lower()
    display_name = (
        (req.name or "").strip()
        or str(decoded.get("name") or "").strip()
        or email.split("@")[0].replace(".", " ").title()
        or "Member"
    )
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Match by firebase_uid first
    user = await users_collection.find_one({"firebase_uid": fb_uid})

    # 2. Or link existing account with the same email!
    if not user and email:
        user = await users_collection.find_one({"email": email})
        if user:
            if "id" not in user:
                user["id"] = str(user["_id"])
            await users_collection.update_one(
                {"id": user["id"]},
                {"$set": {"firebase_uid": fb_uid, "is_guest": False, "updated_at": now_iso}},
            )
            user["firebase_uid"] = fb_uid
            user["is_guest"] = False

    # If user already existed and caller was a Guest, carry over Guest hobbies if permanent account had none!
    if user and guest_user and guest_user.get("is_guest") and str(user.get("id")) != str(guest_user.get("id")):
        if not (user.get("hobbies") or []) and (guest_user.get("hobbies") or []):
            carry = {
                "hobbies": guest_user["hobbies"],
                "city": guest_user.get("city") or user.get("city") or "Bengaluru",
                "onboarding_completed": True,
            }
            await users_collection.update_one({"id": user["id"]}, {"$set": carry})
            user.update(carry)

    # 3. Seamless in-place Guest upgrade if no permanent account exists for this Google identity yet!
    if not user and guest_user and guest_user.get("is_guest"):
        guest_id = str(guest_user["id"])
        guest_hobbies = list(guest_user.get("hobbies") or [])
        updates = {
            "firebase_uid": fb_uid,
            "email": email,
            "name": display_name[:60],
            "city": (guest_user.get("city") or req.city or "Bengaluru").strip() or "Bengaluru",
            "onboarding_completed": bool(guest_user.get("onboarding_completed")) or len(guest_hobbies) > 0,
            "is_guest": False,
            "updated_at": now_iso,
        }
        await users_collection.update_one({"id": guest_id}, {"$set": updates})
        user = await users_collection.find_one({"id": guest_id}) or {**guest_user, **updates}

    # 4. Or create a fresh AfterPhive account for this Google/Firebase user
    if not user:
        uid = uuid.uuid4().hex[:24]
        user = {
            "_id": uid,
            "id": uid,
            "firebase_uid": fb_uid,
            "email": email,
            "password_hash": "",
            "name": display_name[:60],
            "bio": "",
            "city": (req.city or "Bengaluru").strip() or "Bengaluru",
            "hobbies": [],
            "photos": [],
            "skill_level": "Casual / Just for Fun",
            "availability": ["Weekday Evenings (5–9 PM)"],
            "looking_for": ["1-on-1 Buddy", "Group Squads"],
            "avatar_emoji": "🏸",
            "avatar_color": "#FF6B4A",
            "onboarding_completed": False,
            "is_guest": False,
            "is_demo": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        await users_collection.insert_one(user)

    return _issue_auth_response(user)
