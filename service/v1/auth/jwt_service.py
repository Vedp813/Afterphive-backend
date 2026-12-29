import os
import random
import uuid
from datetime import datetime, timedelta, timezone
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
from common.util.verify_user import DELETED_USER_IDS
from config.db.mongo_db import (
    blocks_collection,
    conversations_collection,
    group_invites_collection,
    matches_collection,
    password_resets_collection,
    swipes_collection,
    users_collection,
)
from service.v1.hobbies.catalog import clean_hobby_list, emoji_for_hobby, serialize_user
from service.v1.location.cities import build_city_geo_fields, normalize_city_display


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
    avatar_color: Optional[str] = Field(default="#F2542D")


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


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    code: str = Field(..., min_length=6, max_length=6)
    new_password: str = Field(..., min_length=6, max_length=128)


class AuthTokensResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: Dict[str, Any]


def _clean_hobbies(raw: List[str]) -> List[str]:
    return clean_hobby_list(raw, max_items=20)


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
        merged_hobbies = req_hobbies or _clean_hobbies(list(guest_user.get("hobbies") or []))
        city_clean = (req.city or "").strip()
        if not city_clean or city_clean == "Bengaluru":
            city_clean = (guest_user.get("city") or req.city or "Bengaluru").strip()
        city_clean = normalize_city_display(city_clean or "Bengaluru")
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
            "city": city_clean,
            **build_city_geo_fields(city_clean),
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

    norm_city = normalize_city_display(req.city or "Bengaluru")
    user_doc: Dict[str, Any] = {
        "_id": uid,
        "id": uid,
        "email": email,
        "password_hash": hash_password(req.password),
        "name": req.name.strip(),
        "bio": (req.bio or "").strip(),
        "city": norm_city,
        **build_city_geo_fields(norm_city),
        "hobbies": hobbies,
        "photos": [],
        "skill_level": (req.skill_level or "Casual / Just for Fun").strip(),
        "availability": req.availability or ["Weekday Evenings (5–9 PM)"],
        "looking_for": ["1-on-1 Buddy", "Group Squads"],
        "avatar_emoji": avatar_emoji,
        "avatar_color": (req.avatar_color or "#F2542D").strip(),
        "onboarding_completed": len(hobbies) > 0,
        "is_guest": False,
        "is_demo": False,
        "verified_meetups_count": 0,
        "show_up_count": 0,
        "daily_likes_used": 0,
        "likes_window_id": 0,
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

    if guest_user and guest_user.get("is_guest") and not (user.get("hobbies") or []) and (guest_user.get("hobbies") or []):
        norm_city = normalize_city_display(guest_user.get("city") or user.get("city") or "Bengaluru")
        carry = {
            "hobbies": _clean_hobbies(list(guest_user["hobbies"])),
            "city": norm_city,
            **build_city_geo_fields(norm_city),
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

    norm_city = normalize_city_display(req.city or "Bengaluru")
    user_doc: Dict[str, Any] = {
        "_id": uid,
        "id": uid,
        "email": email,
        "password_hash": "",
        "name": name,
        "bio": "",
        "city": norm_city,
        **build_city_geo_fields(norm_city),
        "hobbies": hobbies,
        "photos": [],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "looking_for": ["1-on-1 Buddy", "Group Squads"],
        "avatar_emoji": emoji_for_hobby(hobbies[0]) if hobbies else "⚡",
        "avatar_color": "#F2542D",
        "onboarding_completed": len(hobbies) > 0,
        "is_guest": True,
        "is_demo": False,
        "verified_meetups_count": 0,
        "show_up_count": 0,
        "daily_likes_used": 0,
        "likes_window_id": 0,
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

    user = await users_collection.find_one({"firebase_uid": fb_uid})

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

    if user and guest_user and guest_user.get("is_guest") and str(user.get("id")) != str(guest_user.get("id")):
        if not (user.get("hobbies") or []) and (guest_user.get("hobbies") or []):
            norm_city = normalize_city_display(guest_user.get("city") or user.get("city") or "Bengaluru")
            carry = {
                "hobbies": _clean_hobbies(list(guest_user["hobbies"])),
                "city": norm_city,
                **build_city_geo_fields(norm_city),
                "onboarding_completed": True,
            }
            await users_collection.update_one({"id": user["id"]}, {"$set": carry})
            user.update(carry)

    if not user and guest_user and guest_user.get("is_guest"):
        guest_id = str(guest_user["id"])
        guest_hobbies = _clean_hobbies(list(guest_user.get("hobbies") or []))
        norm_city = normalize_city_display(guest_user.get("city") or req.city or "Bengaluru")
        updates = {
            "firebase_uid": fb_uid,
            "email": email,
            "name": display_name[:60],
            "city": norm_city,
            **build_city_geo_fields(norm_city),
            "hobbies": guest_hobbies,
            "onboarding_completed": bool(guest_user.get("onboarding_completed")) or len(guest_hobbies) > 0,
            "is_guest": False,
            "updated_at": now_iso,
        }
        await users_collection.update_one({"id": guest_id}, {"$set": updates})
        user = await users_collection.find_one({"id": guest_id}) or {**guest_user, **updates}

    if not user:
        uid = uuid.uuid4().hex[:24]
        norm_city = normalize_city_display(req.city or "Bengaluru")
        user = {
            "_id": uid,
            "id": uid,
            "firebase_uid": fb_uid,
            "email": email,
            "password_hash": "",
            "name": display_name[:60],
            "bio": "",
            "city": norm_city,
            **build_city_geo_fields(norm_city),
            "hobbies": [],
            "photos": [],
            "skill_level": "Casual / Just for Fun",
            "availability": ["Weekday Evenings (5–9 PM)"],
            "looking_for": ["1-on-1 Buddy", "Group Squads"],
            "avatar_emoji": "🏸",
            "avatar_color": "#F2542D",
            "onboarding_completed": False,
            "is_guest": False,
            "is_demo": False,
            "verified_meetups_count": 0,
            "show_up_count": 0,
            "daily_likes_used": 0,
            "likes_window_id": 0,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
        await users_collection.insert_one(user)

    return _issue_auth_response(user)


async def request_password_reset(req: ForgotPasswordRequest) -> Dict[str, Any]:
    email = str(req.email).strip().lower()
    user = await users_collection.find_one({"email": email})
    now_dt = datetime.now(timezone.utc)
    code = f"{random.randint(100000, 999999)}"

    if user and not user.get("is_demo"):
        await password_resets_collection.delete_many({"email": email})
        await password_resets_collection.insert_one(
            {
                "_id": uuid.uuid4().hex[:24],
                "email": email,
                "code_hash": hash_password(code),
                "expires_at": (now_dt + timedelta(minutes=15)).isoformat(),
                "attempts": 0,
                "created_at": now_dt.isoformat(),
            }
        )

    is_prod = (os.getenv("ENVIRONMENT") or "development").strip().lower() == "production"
    resp: Dict[str, Any] = {
        "sent": True,
        "message": "If an account exists for this email, a 6-digit reset code has been generated.",
    }
    if not is_prod and user:
        resp["dev_reset_code"] = code
    return resp


async def confirm_password_reset(req: ResetPasswordRequest) -> AuthTokensResponse:
    email = str(req.email).strip().lower()
    record = await password_resets_collection.find_one({"email": email})
    if not record:
        raise HTTPException(status_code=400, detail="Invalid or expired reset code.")

    try:
        exp = datetime.fromisoformat(str(record["expires_at"]).replace("Z", "+00:00"))
        if exp < datetime.now(timezone.utc):
            await password_resets_collection.delete_many({"email": email})
            raise HTTPException(status_code=400, detail="Reset code has expired. Request a new one.")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid reset code state.")

    if int(record.get("attempts") or 0) >= 5:
        await password_resets_collection.delete_many({"email": email})
        raise HTTPException(status_code=429, detail="Too many attempts. Request a new reset code.")

    if not verify_password(req.code.strip(), record.get("code_hash")):
        await password_resets_collection.update_one(
            {"_id": record["_id"]},
            {"$inc": {"attempts": 1}},
        )
        raise HTTPException(status_code=400, detail="Incorrect 6-digit reset code.")

    user = await users_collection.find_one({"email": email})
    if not user:
        raise HTTPException(status_code=404, detail="Account not found.")

    now_iso = datetime.now(timezone.utc).isoformat()
    await users_collection.update_one(
        {"id": str(user["id"])},
        {"$set": {"password_hash": hash_password(req.new_password), "updated_at": now_iso}},
    )
    await password_resets_collection.delete_many({"email": email})
    updated = await users_collection.find_one({"id": str(user["id"])}) or user
    return _issue_auth_response(updated)


async def delete_my_account(me: Dict[str, Any]) -> Dict[str, Any]:
    """Permanent GDPR / App Store / Google Play self-serve account deletion."""
    uid = str(me["id"])
    await swipes_collection.delete_many({"$or": [{"swiper_id": uid}, {"target_id": uid}]})
    await matches_collection.delete_many({"user_ids": uid})
    await blocks_collection.delete_many({"$or": [{"blocker_id": uid}, {"blocked_id": uid}]})
    await group_invites_collection.delete_many({"$or": [{"inviter_id": uid}, {"invitee_id": uid}]})
    await conversations_collection.delete_many({"type": "direct", "member_ids": uid})
    await conversations_collection.update_many(
        {"type": "group", "member_ids": uid},
        {"$pull": {"member_ids": uid}},
    )
    if me.get("email"):
        await password_resets_collection.delete_many({"email": str(me["email"]).lower()})
    await users_collection.delete_one({"id": uid})
    DELETED_USER_IDS.add(uid)
    return {"deleted": True, "user_id": uid}
