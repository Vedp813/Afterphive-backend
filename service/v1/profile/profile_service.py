import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field

from config.db.mongo_db import (
    blocks_collection,
    conversations_collection,
    messages_collection,
    reports_collection,
    users_collection,
)
from service.v1.hobbies.catalog import (
    clean_hobby_list,
    emoji_for_hobby,
    normalize_hobby_tag,
    serialize_user,
)
from service.v1.location.cities import build_city_geo_fields, normalize_city_display
from service.v1.matching.matching_service import compute_compatibility

MODERATION_AUTO_HIDE_REPORT_THRESHOLD = 3


class UpdateProfileRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    bio: Optional[str] = Field(default=None, max_length=320)
    city: Optional[str] = Field(default=None, max_length=80)
    hobbies: Optional[List[str]] = None
    photos: Optional[List[str]] = None
    skill_level: Optional[str] = Field(default=None, max_length=50)
    availability: Optional[List[str]] = None
    looking_for: Optional[List[str]] = None
    avatar_emoji: Optional[str] = Field(default=None, max_length=8)
    avatar_color: Optional[str] = Field(default=None, max_length=16)
    onboarding_completed: Optional[bool] = None


class FreeTonightRequest(BaseModel):
    active: bool = Field(default=True)
    activity: Optional[str] = Field(default=None, max_length=40)
    note: Optional[str] = Field(default=None, max_length=100)


class FcmTokenRequest(BaseModel):
    token: str = Field(..., min_length=8, max_length=4096)
    platform: Optional[str] = Field(default="mobile", max_length=30)


class SafetyActionRequest(BaseModel):
    target_user_id: Optional[str] = Field(default=None, max_length=80)
    target_type: str = Field(default="user", pattern="^(user|group|message)$")
    target_id: Optional[str] = Field(default=None, max_length=80)
    conversation_id: Optional[str] = Field(default=None, max_length=80)
    reason: Optional[str] = Field(default="Inappropriate behavior", max_length=200)
    details: Optional[str] = Field(default="", max_length=600)


async def update_my_profile(me: Dict[str, Any], req: UpdateProfileRequest) -> Dict[str, Any]:
    my_id = str(me["id"])
    updates: Dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}

    if req.name is not None:
        updates["name"] = req.name.strip()
    if req.bio is not None:
        updates["bio"] = req.bio.strip()
    if req.city is not None:
        norm_city = normalize_city_display(req.city)
        updates["city"] = norm_city
        updates.update(build_city_geo_fields(norm_city))
    if req.hobbies is not None:
        cleaned = clean_hobby_list(req.hobbies, max_items=20)
        updates["hobbies"] = cleaned
        if cleaned and not req.avatar_emoji and (me.get("avatar_emoji") in (None, "", "⚡")):
            updates["avatar_emoji"] = emoji_for_hobby(cleaned[0])
        if cleaned:
            updates["onboarding_completed"] = True
    if req.skill_level is not None:
        updates["skill_level"] = req.skill_level.strip()
    if req.availability is not None:
        updates["availability"] = [a.strip() for a in req.availability if a.strip()]
    if req.looking_for is not None:
        updates["looking_for"] = [x.strip() for x in req.looking_for if x.strip()]
    if req.avatar_emoji is not None and req.avatar_emoji.strip():
        updates["avatar_emoji"] = req.avatar_emoji.strip()
    if req.avatar_color is not None and req.avatar_color.strip():
        updates["avatar_color"] = req.avatar_color.strip()
    if req.onboarding_completed is not None:
        updates["onboarding_completed"] = req.onboarding_completed
    if req.photos is not None:
        cleaned_photos: List[str] = []
        for raw_photo in req.photos[:2]:
            p = (raw_photo or "").strip()
            if not p:
                continue
            if not (p.startswith("data:image/") or p.startswith("https://") or p.startswith("http://")):
                raise HTTPException(status_code=400, detail="Invalid photo format.")
            if len(p) > 400_000:
                raise HTTPException(status_code=413, detail="Photo exceeds max compressed size (300 KB).")
            cleaned_photos.append(p)
        updates["photos"] = cleaned_photos

    await users_collection.update_one({"id": my_id}, {"$set": updates})
    updated = await users_collection.find_one({"id": my_id})
    return serialize_user(updated or {**me, **updates}, include_private=True)


async def set_free_tonight_flare(
    me: Dict[str, Any],
    req: FreeTonightRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    if me.get("is_guest"):
        raise HTTPException(
            status_code=403,
            detail="Sign in with Google or Email to post a Free Tonight flare.",
        )

    my_id = str(me["id"])
    utc_now = datetime.now(timezone.utc)
    now_iso = utc_now.isoformat()

    if not req.active:
        updates = {
            "free_tonight_until": "",
            "free_tonight_text": "",
            "updated_at": now_iso,
        }
    else:
        clamped_offset = max(-720, min(840, int(tz_offset_minutes or 0)))
        offset_delta = timedelta(minutes=clamped_offset)
        local_now = utc_now + offset_delta
        tonight_11pm_local = local_now.replace(hour=23, minute=0, second=0, microsecond=0)
        if tonight_11pm_local <= local_now + timedelta(minutes=30):
            # If activated right around 11 PM, stay visible for 3 hours so late games can still form!
            expires_utc = utc_now + timedelta(hours=3)
        else:
            expires_utc = tonight_11pm_local - offset_delta

        hobbies = clean_hobby_list([str(h) for h in (me.get("hobbies") or [])])
        chosen_activity = normalize_hobby_tag(req.activity or "") or (
            hobbies[0] if hobbies else "an evening hangout"
        )
        custom_note = (req.note or "").strip()
        city_label = (me.get("city") or "town").split("·")[-1].strip()
        flare_text = custom_note or f"Down for {chosen_activity} tonight in {city_label}"

        updates = {
            "free_tonight_until": expires_utc.isoformat(),
            "free_tonight_text": flare_text[:100],
            "updated_at": now_iso,
        }

    await users_collection.update_one({"id": my_id}, {"$set": updates})
    updated = await users_collection.find_one({"id": my_id})
    return serialize_user(updated or {**me, **updates}, include_private=True)


async def get_user_profile(viewer: Dict[str, Any], target_user_id: str) -> Dict[str, Any]:
    target = await users_collection.find_one({"id": target_user_id})
    if not target or target.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="User profile not found.")
    card = serialize_user(target, include_private=(str(viewer["id"]) == str(target["id"])))
    if str(viewer["id"]) != str(target["id"]):
        card.update(compute_compatibility(viewer, target))
    return card


async def block_user(me: Dict[str, Any], req: SafetyActionRequest) -> Dict[str, Any]:
    my_id = str(me["id"])
    target_id = (req.target_user_id or req.target_id or "").strip()
    if not target_id or target_id == my_id:
        raise HTTPException(status_code=400, detail="Invalid user to block.")

    now_iso = datetime.now(timezone.utc).isoformat()
    await blocks_collection.update_one(
        {"blocker_id": my_id, "blocked_id": target_id},
        {
            "$set": {
                "blocker_id": my_id,
                "blocked_id": target_id,
                "reason": (req.reason or "").strip(),
                "created_at": now_iso,
            }
        },
        upsert=True,
    )
    return {"blocked": True, "target_user_id": target_id}


async def report_user(me: Dict[str, Any], req: SafetyActionRequest) -> Dict[str, Any]:
    """
    Google Play UGC compliant moderation endpoint supporting:
      - target_type == 'user'
      - target_type == 'group'
      - target_type == 'message'
    Immediately hides reported messages/groups from the reporter's feed and auto-quarantines
    targets reaching >= 3 distinct community reports.
    """
    my_id = str(me["id"])
    target_type = (req.target_type or "user").strip().lower()
    target_id = (req.target_id or req.target_user_id or "").strip()

    if not target_id:
        raise HTTPException(status_code=400, detail="Report target ID is required.")
    if target_type == "user" and target_id == my_id:
        raise HTTPException(status_code=400, detail="Cannot report your own profile.")

    now_iso = datetime.now(timezone.utc).isoformat()
    rep_id = f"rep_{uuid.uuid4().hex[:18]}"
    await reports_collection.update_one(
        {"reporter_id": my_id, "target_type": target_type, "target_id": target_id},
        {
            "$set": {
                "id": rep_id,
                "reporter_id": my_id,
                "target_type": target_type,
                "target_id": target_id,
                "target_user_id": (req.target_user_id or (target_id if target_type == "user" else "")).strip(),
                "conversation_id": (req.conversation_id or "").strip(),
                "reason": (req.reason or "Reported").strip(),
                "details": (req.details or "").strip(),
                "status": "pending",
                "created_at": now_iso,
            },
            "$setOnInsert": {"_id": rep_id},
        },
        upsert=True,
    )

    # Immediately hide reported message or group for the reporting user (Google Play UGC policy)
    if target_type == "message":
        await messages_collection.update_one(
            {"id": target_id},
            {"$addToSet": {"reported_by_user_ids": my_id}},
        )
    elif target_type == "group":
        await conversations_collection.update_one(
            {"id": target_id},
            {"$addToSet": {"reported_by_user_ids": my_id}},
        )

    # Auto-quarantine target globally once >= 3 distinct users report it
    total_reports = await reports_collection.count_documents(
        {"target_type": target_type, "target_id": target_id}
    )
    auto_hidden = False
    if total_reports >= MODERATION_AUTO_HIDE_REPORT_THRESHOLD:
        auto_hidden = True
        if target_type == "user":
            await users_collection.update_one({"id": target_id}, {"$set": {"moderation_hidden": True}})
        elif target_type == "group":
            await conversations_collection.update_one({"id": target_id}, {"$set": {"moderation_hidden": True}})
        elif target_type == "message":
            await messages_collection.update_one({"id": target_id}, {"$set": {"moderation_hidden": True}})

    return {
        "reported": True,
        "report_id": rep_id,
        "target_type": target_type,
        "target_id": target_id,
        "auto_hidden": auto_hidden,
    }


async def register_fcm_token(me: Dict[str, Any], req: FcmTokenRequest) -> Dict[str, Any]:
    my_id = str(me["id"])
    tok = req.token.strip()
    existing = [str(t) for t in (me.get("fcm_tokens") or []) if str(t).strip() and str(t) != tok]
    updated_tokens = ([tok] + existing)[:5]
    await users_collection.update_one(
        {"id": my_id},
        {"$set": {"fcm_tokens": updated_tokens, "updated_at": datetime.now(timezone.utc).isoformat()}},
    )
    return {"registered": True, "device_count": len(updated_tokens)}


async def unregister_fcm_token(me: Dict[str, Any], req: FcmTokenRequest) -> Dict[str, Any]:
    my_id = str(me["id"])
    await users_collection.update_one(
        {"id": my_id},
        {"$pull": {"fcm_tokens": req.token.strip()}},
    )
    return {"removed": True}
