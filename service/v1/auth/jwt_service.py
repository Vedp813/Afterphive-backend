import os
import secrets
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
from common.util.verify_user import DELETED_USER_IDS, is_user_deleted
from config.db.mongo_db import (
    USING_MONGODB,
    blocks_collection,
    conversations_collection,
    deleted_users_collection,
    group_invites_collection,
    matches_collection,
    messages_collection,
    password_resets_collection,
    reports_collection,
    swipes_collection,
    users_collection,
    vouch_events_collection,
)
from service.v1.chat import chat_service
from service.v1.hobbies.catalog import clean_hobby_list, emoji_for_hobby, serialize_user
from service.v1.location.cities import build_city_geo_fields, normalize_city_display
from service.v1.realtime.ws_manager import ws_manager


class RegisterEmailRequest(BaseModel):
    email: EmailStr
    password: str = Field(..., min_length=6, max_length=128)
    name: str = Field(..., min_length=1, max_length=60)
    city: Optional[str] = Field(default=None)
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
    tok_ver = int(user_doc.get("token_version") or 0)
    return AuthTokensResponse(
        access_token=create_jwt_token(uid, email, token_type="access", token_version=tok_ver),
        refresh_token=create_jwt_token(uid, email, token_type="refresh", token_version=tok_ver),
        user=serialize_user(user_doc, include_private=True),
    )


async def _merge_and_purge_guest_into_existing_user(
    user: Dict[str, Any],
    guest_user: Optional[Dict[str, Any]],
) -> None:
    if not guest_user or not guest_user.get("is_guest"):
        return
    guest_id = str(guest_user.get("id") or "")
    user_id = str(user.get("id") or "")
    if not guest_id or guest_id == user_id:
        return

    carry: Dict[str, Any] = {}
    if not (user.get("hobbies") or []) and (guest_user.get("hobbies") or []):
        carry["hobbies"] = _clean_hobbies(list(guest_user["hobbies"]))
        carry["onboarding_completed"] = True
    if not (user.get("bio") or "").strip() and (guest_user.get("bio") or "").strip():
        carry["bio"] = str(guest_user["bio"]).strip()
    if not (user.get("photos") or []) and (guest_user.get("photos") or []):
        carry["photos"] = list(guest_user["photos"])[:2]
    if guest_user.get("city") and (not user.get("city") or user.get("city") == "Nearby"):
        norm_city = normalize_city_display(str(guest_user["city"]))
        carry["city"] = norm_city
        carry.update(build_city_geo_fields(norm_city))
    if guest_user.get("skill_level") and not user.get("skill_level"):
        carry["skill_level"] = guest_user["skill_level"]
    if guest_user.get("availability") and not user.get("availability"):
        carry["availability"] = list(guest_user["availability"])

    if carry:
        await users_collection.update_one({"id": user_id}, {"$set": carry})
        user.update(carry)

    await swipes_collection.delete_many({"$or": [{"swiper_id": guest_id}, {"target_id": guest_id}]})
    await users_collection.delete_one({"id": guest_id})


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
        explicit_city = (req.city or "").strip()
        city_raw = explicit_city or (guest_user.get("city") or "Bengaluru").strip()
        city_clean = normalize_city_display(city_raw or "Bengaluru")
        bio_clean = (req.bio or "").strip() or (guest_user.get("bio") or "")
        avatar_emoji = (req.avatar_emoji or "").strip() or (
            guest_user.get("avatar_emoji")
            or (emoji_for_hobby(merged_hobbies[0]) if merged_hobbies else "⚡")
        )
        updates = {
            "email": email,
            "email_verified": False,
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
        "email_verified": False,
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
    if user.get("moderation_hidden"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account suspended due to community safety reports.",
        )
    if "id" not in user:
        user["id"] = str(user["_id"])
        await users_collection.update_one({"_id": user["_id"]}, {"$set": {"id": user["id"]}})

    await _merge_and_purge_guest_into_existing_user(user, guest_user)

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

    if await is_user_deleted(uid):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account has been deleted.",
        )

    user = await users_collection.find_one({"id": uid})
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account not found.",
        )
    if user.get("moderation_hidden"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account suspended due to community safety reports.",
        )
    if int(payload.get("ver") or 0) != int(user.get("token_version") or 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token revoked after password change. Please sign in again.",
        )
    return _issue_auth_response(user)


async def login_with_firebase_token(
    req: FirebaseLoginRequest,
    guest_user: Optional[Dict[str, Any]] = None,
) -> AuthTokensResponse:
    decoded = await verify_firebase_id_token(req.id_token)
    fb_uid = str(decoded.get("user_id") or decoded.get("sub") or "").strip()
    raw_email = str(decoded.get("email") or "").strip().lower()
    email_verified = decoded.get("email_verified") is True
    if raw_email and not email_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email address with your sign-in provider before continuing.",
        )
    email = raw_email or f"{fb_uid}@firebase.afterphive.app"
    display_name = (
        (req.name or "").strip()
        or str(decoded.get("name") or "").strip()
        or email.split("@")[0].replace(".", " ").title()
        or "Member"
    )
    now_iso = datetime.now(timezone.utc).isoformat()

    user = await users_collection.find_one({"firebase_uid": fb_uid})

    if not user and raw_email and email_verified:
        user = await users_collection.find_one({"email": raw_email})
        if user:
            if "id" not in user:
                user["id"] = str(user["_id"])
            uid_existing = str(user["id"])
            was_unverified = not bool(user.get("email_verified"))
            set_fields: Dict[str, Any] = {
                "firebase_uid": fb_uid,
                "email_verified": True,
                "is_guest": False,
                "updated_at": now_iso,
            }
            update_op: Dict[str, Any] = {"$set": set_fields}
            if was_unverified:
                # Defend against pre-registration account takeover: wipe unverified password & revoke prior sessions!
                set_fields["password_hash"] = ""
                update_op["$inc"] = {"token_version": 1}
            await users_collection.update_one({"id": uid_existing}, update_op)
            if was_unverified:
                await ws_manager.disconnect_all_for_user(uid_existing)
            user = await users_collection.find_one({"id": uid_existing}) or {
                **user,
                **set_fields,
                "token_version": int(user.get("token_version") or 0) + (1 if was_unverified else 0),
            }

    if user and user.get("moderation_hidden"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account suspended due to community safety reports.",
        )

    if user and guest_user and guest_user.get("is_guest") and str(user.get("id")) != str(guest_user.get("id")):
        await _merge_and_purge_guest_into_existing_user(user, guest_user)

    if not user and guest_user and guest_user.get("is_guest"):
        guest_id = str(guest_user["id"])
        guest_hobbies = _clean_hobbies(list(guest_user.get("hobbies") or []))
        norm_city = normalize_city_display(guest_user.get("city") or req.city or "Bengaluru")
        updates = {
            "firebase_uid": fb_uid,
            "email": email,
            "email_verified": email_verified,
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
            "email_verified": email_verified,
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
    code = f"{secrets.randbelow(900000) + 100000}"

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
    allow_dev_code = not is_prod and (
        not USING_MONGODB or (os.getenv("ALLOW_DEV_RESET_CODE") or "").strip().lower() == "true"
    )
    resp: Dict[str, Any] = {
        "sent": True,
        "message": "If an account exists for this email, a 6-digit reset code has been generated.",
    }
    if allow_dev_code and user and not user.get("is_demo"):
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
    if user.get("moderation_hidden"):
        raise HTTPException(status_code=403, detail="Account suspended due to community safety reports.")

    now_iso = datetime.now(timezone.utc).isoformat()
    uid = str(user["id"])
    await users_collection.update_one(
        {"id": uid},
        {
            "$set": {
                "password_hash": hash_password(req.new_password),
                "email_verified": True,
                "updated_at": now_iso,
            },
            "$inc": {"token_version": 1},
        },
    )
    await password_resets_collection.delete_many({"email": email})
    await ws_manager.disconnect_all_for_user(uid)
    updated = await users_collection.find_one({"id": uid}) or {
        **user,
        "token_version": int(user.get("token_version") or 0) + 1,
    }
    return _issue_auth_response(updated)


async def delete_my_account(me: Dict[str, Any]) -> Dict[str, Any]:
    """Permanent GDPR / App Store / Google Play self-serve account deletion."""
    uid = str(me["id"])
    now_dt = datetime.now(timezone.utc)
    DELETED_USER_IDS.add(uid)
    await deleted_users_collection.update_one(
        {"id": uid},
        {
            "$set": {
                "id": uid,
                "deleted_at": now_dt.isoformat(),
                "expires_at": now_dt + timedelta(days=35),
            },
            "$setOnInsert": {"_id": uid},
        },
        upsert=True,
    )
    await ws_manager.disconnect_all_for_user(uid)

    # Delete 1-on-1 DM threads and all messages inside them
    direct_convs = await conversations_collection.find({"type": "direct", "member_ids": uid}).to_list(length=500)
    direct_ids = [str(c.get("id")) for c in direct_convs if c.get("id")]
    if direct_ids:
        await messages_collection.delete_many({"conversation_id": {"$in": direct_ids}})
    await conversations_collection.delete_many({"type": "direct", "member_ids": uid})

    # Release spots on any Meetup Plans where uid had RSVPed or waitlisted (atomic per-plan lock!)
    plan_msgs = await messages_collection.find(
        {
            "message_type": "plan",
            "$or": [
                {"plan.rsvp_user_ids": uid},
                {"plan.waitlist_user_ids": uid},
            ],
        }
    ).to_list(length=5000)
    for m in plan_msgs:
        mid = str(m.get("id") or "")
        if not mid:
            continue
        async with chat_service._get_plan_lock(mid):
            fresh_m = await messages_collection.find_one({"id": mid})
            plan = (fresh_m or m).get("plan")
            if not isinstance(plan, dict):
                continue
            rsvps = [str(x) for x in (plan.get("rsvp_user_ids") or [])]
            waitlist = [str(x) for x in (plan.get("waitlist_user_ids") or [])]
            if uid not in rsvps and uid not in waitlist:
                continue
            updated_plan = dict(plan)
            if uid in rsvps:
                rsvps = [x for x in rsvps if x != uid]
                raw_max = updated_plan.get("max_spots")
                max_spots = int(raw_max) if isinstance(raw_max, (int, float)) and int(raw_max) >= 2 else None
                if max_spots and len(rsvps) < max_spots and waitlist:
                    rsvps.append(waitlist.pop(0))
            if uid in waitlist:
                waitlist = [x for x in waitlist if x != uid]
            updated_plan["rsvp_user_ids"] = rsvps
            updated_plan["waitlist_user_ids"] = waitlist
            await messages_collection.update_one({"id": mid}, {"$set": {"plan": updated_plan}})

    # Purge user-authored group messages and scrub any stale group previews
    affected_groups = await conversations_collection.find({"type": "group", "member_ids": uid}).to_list(length=200)
    await messages_collection.delete_many({"sender_id": uid})
    for grp in affected_groups:
        gid = str(grp.get("id") or "")
        if not gid:
            continue
        latest = (
            await messages_collection.find({"conversation_id": gid, "moderation_hidden": {"$ne": True}})
            .sort("created_at", -1)
            .limit(1)
            .to_list(length=1)
        )
        preview_text = str(latest[0].get("text") or "") if latest else str(grp.get("description") or "")
        await conversations_collection.update_one(
            {"id": gid},
            {
                "$pull": {
                    "member_ids": uid,
                    "muted_user_ids": uid,
                    "all_alerts_user_ids": uid,
                },
                "$set": {"last_message_text": preview_text},
            },
        )

    await swipes_collection.delete_many({"$or": [{"swiper_id": uid}, {"target_id": uid}]})
    await matches_collection.delete_many({"user_ids": uid})
    await blocks_collection.delete_many({"$or": [{"blocker_id": uid}, {"blocked_id": uid}]})
    await group_invites_collection.delete_many({"$or": [{"inviter_id": uid}, {"invitee_id": uid}]})
    await reports_collection.delete_many(
        {"$or": [{"reporter_id": uid}, {"target_id": uid}, {"target_user_id": uid}]}
    )
    await vouch_events_collection.delete_many({"$or": [{"attendee_id": uid}, {"vouched_by": uid}]})
    if me.get("email"):
        await password_resets_collection.delete_many({"email": str(me["email"]).lower()})
    await users_collection.delete_one({"id": uid})
    return {"deleted": True, "user_id": uid}
