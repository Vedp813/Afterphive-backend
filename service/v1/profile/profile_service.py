import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException
from pydantic import BaseModel, Field

from config.db.mongo_db import (
    blocks_collection,
    conversations_collection,
    group_invites_collection,
    matches_collection,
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
from service.v1.realtime.ws_manager import ws_manager

MODERATION_AUTO_HIDE_REPORT_THRESHOLD = 3
_ALLOWED_DATA_IMAGE_PREFIXES = (
    "data:image/jpeg;base64,",
    "data:image/jpg;base64,",
    "data:image/png;base64,",
    "data:image/webp;base64,",
)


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
            p_lower = p.lower()
            is_valid_raster_data = any(p_lower.startswith(pref) for pref in _ALLOWED_DATA_IMAGE_PREFIXES)
            is_valid_https = p_lower.startswith("https://")
            if not (is_valid_raster_data or is_valid_https):
                raise HTTPException(
                    status_code=400,
                    detail="Invalid photo format. Only JPEG, PNG, WebP, or HTTPS image URLs are allowed.",
                )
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
    viewer_id = str(viewer["id"])
    target_id = (target_user_id or "").strip()
    if viewer_id != target_id:
        block_doc = await blocks_collection.find_one(
            {
                "$or": [
                    {"blocker_id": viewer_id, "blocked_id": target_id},
                    {"blocker_id": target_id, "blocked_id": viewer_id},
                ]
            }
        )
        if block_doc:
            raise HTTPException(status_code=403, detail="User profile unavailable.")

    target = await users_collection.find_one({"id": target_id})
    if not target or target.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="User profile not found.")
    if viewer_id != str(target["id"]) and target.get("is_guest"):
        raise HTTPException(status_code=404, detail="User profile not found.")
    card = serialize_user(target, include_private=(viewer_id == str(target["id"])))
    if viewer_id != str(target["id"]):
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
    pair_key = ":".join(sorted([my_id, target_id]))
    await matches_collection.delete_many({"pair_key": pair_key})
    await group_invites_collection.delete_many(
        {
            "$or": [
                {"inviter_id": my_id, "invitee_id": target_id, "status": "pending"},
                {"inviter_id": target_id, "invitee_id": my_id, "status": "pending"},
            ]
        }
    )
    dm_conv = await conversations_collection.find_one({"type": "direct", "pair_key": pair_key})
    if dm_conv and dm_conv.get("id"):
        await ws_manager.disconnect_room(str(dm_conv["id"]))
    return {"blocked": True, "target_user_id": target_id}


async def _recompute_conversation_last_message(conversation_id: str) -> None:
    if not conversation_id:
        return
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv:
        return
    quarantined_docs = await users_collection.find({"moderation_hidden": True}).to_list(length=1000)
    quarantined_uids = [
        str(d.get("id") or d.get("_id"))
        for d in quarantined_docs
        if (d.get("id") or d.get("_id"))
    ]
    query: Dict[str, Any] = {
        "conversation_id": conversation_id,
        "moderation_hidden": {"$ne": True},
    }
    if quarantined_uids:
        query["sender_id"] = {"$nin": quarantined_uids}
    latest_visible = (
        await messages_collection.find(query)
        .sort("created_at", -1)
        .limit(1)
        .to_list(length=1)
    )
    if latest_visible:
        new_text = str(latest_visible[0].get("text") or "")
    else:
        new_text = str(conv.get("description") or "") if conv.get("type") == "group" else ""
    await conversations_collection.update_one(
        {"id": conversation_id},
        {"$set": {"last_message_text": new_text}},
    )


async def report_user(me: Dict[str, Any], req: SafetyActionRequest) -> Dict[str, Any]:
    """
    Google Play UGC compliant moderation endpoint supporting:
      - target_type == 'user'
      - target_type == 'group'
      - target_type == 'message'
    Immediately hides reported messages/groups/users from the reporter's feed and auto-quarantines
    targets reaching >= 3 distinct verified community reports.
    """
    if me.get("is_guest"):
        raise HTTPException(
            status_code=403,
            detail="Sign in with Google or Email to submit community safety reports.",
        )

    my_id = str(me["id"])
    target_type = (req.target_type or "user").strip().lower()
    target_id = (req.target_id or req.target_user_id or "").strip()

    if not target_id:
        raise HTTPException(status_code=400, detail="Report target ID is required.")
    if target_type == "user" and target_id == my_id:
        raise HTTPException(status_code=400, detail="Cannot report your own profile.")

    target_msg: Optional[Dict[str, Any]] = None
    if target_type == "message":
        target_msg = await messages_collection.find_one({"id": target_id})
        if not target_msg:
            raise HTTPException(status_code=404, detail="Message not found.")
        if str(target_msg.get("sender_id") or "") == my_id:
            raise HTTPException(status_code=400, detail="Cannot report your own message.")
        msg_conv_id = str(target_msg.get("conversation_id") or "").strip()
        if msg_conv_id:
            msg_conv = await conversations_collection.find_one({"id": msg_conv_id})
            if msg_conv:
                conv_members = [str(x) for x in (msg_conv.get("member_ids") or [])]
                if my_id not in conv_members and not msg_conv.get("is_public"):
                    raise HTTPException(
                        status_code=403,
                        detail="Only conversation participants can report this message.",
                    )
    elif target_type == "group":
        target_grp = await conversations_collection.find_one({"id": target_id, "type": "group"})
        if target_grp and str(target_grp.get("creator_id") or "") == my_id:
            raise HTTPException(status_code=400, detail="Cannot report your own group.")

    now_iso = datetime.now(timezone.utc).isoformat()
    rep_id = f"rep_{uuid.uuid4().hex[:18]}"
    # Always trust the canonical conversation_id stored on target_msg before caller-supplied conversation_id!
    conv_id_clean = (
        (str(target_msg.get("conversation_id") or "").strip() if target_msg else "")
        or (req.conversation_id or "").strip()
    )
    await reports_collection.update_one(
        {"reporter_id": my_id, "target_type": target_type, "target_id": target_id},
        {
            "$set": {
                "id": rep_id,
                "reporter_id": my_id,
                "target_type": target_type,
                "target_id": target_id,
                "target_user_id": (req.target_user_id or (target_id if target_type == "user" else "")).strip(),
                "conversation_id": conv_id_clean,
                "reason": (req.reason or "Reported").strip(),
                "details": (req.details or "").strip(),
                "status": "pending",
                "created_at": now_iso,
            },
            "$setOnInsert": {"_id": rep_id},
        },
        upsert=True,
    )

    # Immediately hide reported content for the reporting user (Google Play UGC policy)
    if target_type == "message":
        await messages_collection.update_one(
            {"id": target_id},
            {"$addToSet": {"reported_by_user_ids": my_id}},
        )
    elif target_type == "group":
        await conversations_collection.update_one(
            {"id": target_id},
            {
                "$addToSet": {"reported_by_user_ids": my_id},
                "$pull": {"member_ids": my_id},
            },
        )
    elif target_type == "user":
        await blocks_collection.update_one(
            {"blocker_id": my_id, "blocked_id": target_id},
            {
                "$set": {
                    "blocker_id": my_id,
                    "blocked_id": target_id,
                    "reason": (req.reason or "Reported").strip(),
                    "created_at": now_iso,
                }
            },
            upsert=True,
        )
        pair_key = ":".join(sorted([my_id, target_id]))
        await matches_collection.delete_many({"pair_key": pair_key})

    # Auto-quarantine target globally once >= 3 distinct non-guest users report it
    total_reports = await reports_collection.count_documents(
        {"target_type": target_type, "target_id": target_id}
    )
    auto_hidden = False
    if total_reports >= MODERATION_AUTO_HIDE_REPORT_THRESHOLD:
        auto_hidden = True
        if target_type == "user":
            await users_collection.update_one({"id": target_id}, {"$set": {"moderation_hidden": True}})
            await ws_manager.disconnect_all_for_user(target_id)
            affected_convs = await conversations_collection.find({"member_ids": target_id}).to_list(length=200)
            for ac in affected_convs:
                cid = str(ac.get("id") or "")
                if cid:
                    await _recompute_conversation_last_message(cid)
        elif target_type == "group":
            await conversations_collection.update_one({"id": target_id}, {"$set": {"moderation_hidden": True}})
            await ws_manager.disconnect_room(target_id)
        elif target_type == "message":
            await messages_collection.update_one({"id": target_id}, {"$set": {"moderation_hidden": True}})
            await _recompute_conversation_last_message(conv_id_clean)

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
