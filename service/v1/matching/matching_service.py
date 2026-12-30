import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from config.db.mongo_db import (
    blocks_collection,
    conversations_collection,
    matches_collection,
    messages_collection,
    swipes_collection,
    users_collection,
)
from service.v1.hobbies.catalog import (
    CANONICAL_HOBBY_NAMES,
    clean_hobby_list,
    emoji_for_hobby,
    serialize_user,
)
from service.v1.location.cities import (
    compute_city_proximity,
    extract_base_city,
    extract_neighborhood,
    resolve_city_entry,
)
from service.v1.notifications.push_service import notify_user
from service.v1.realtime.ws_manager import ws_manager
from service.v1.seed.demo_seed import (
    ensure_starter_likes_for_user,
    is_demo_seeding_enabled,
    reset_demo_swipes_for_user,
    seed_starter_community_if_enabled,
)

DAILY_LIKES_LIMIT = 10
AFTERPHIVE_RESET_HOUR_LOCAL = 17  # 5:00 PM local time ("AfterPhive Drop")
_USER_SWIPE_LOCKS: Dict[str, asyncio.Lock] = {}


def _get_user_swipe_lock(user_id: str) -> asyncio.Lock:
    lock = _USER_SWIPE_LOCKS.get(user_id)
    if lock is None:
        if len(_USER_SWIPE_LOCKS) > 4096:
            for k in [k for k, lk in _USER_SWIPE_LOCKS.items() if not lk.locked()][:1024]:
                _USER_SWIPE_LOCKS.pop(k, None)
        lock = asyncio.Lock()
        _USER_SWIPE_LOCKS[user_id] = lock
    return lock


class SwipeRequest(BaseModel):
    target_user_id: str
    action: str = Field(..., pattern="^(pass|like|spark)$")
    note: Optional[str] = Field(default=None, max_length=240)
    hobby_focus: Optional[str] = Field(default=None, max_length=50)


def current_5pm_window_id(tz_offset_minutes: int = 0) -> int:
    """
    Zero-cron lazy 5:00 PM local quota window ID (YYYYMMDD of the 5 PM-shifted day).
    Eliminates 5:00 PM batch UPDATE write storms across millions of user documents.
    """
    clamped_offset = max(-720, min(840, int(tz_offset_minutes or 0)))
    local_now = datetime.now(timezone.utc) + timedelta(minutes=clamped_offset)
    shifted = local_now - timedelta(hours=AFTERPHIVE_RESET_HOUR_LOCAL)
    return int(shifted.strftime("%Y%m%d"))


def afterphive_cycle_bounds_utc(tz_offset_minutes: int = 0) -> Tuple[datetime, datetime, int]:
    """
    Computes the current 5:00 PM -> next-day 5:00 PM local 'AfterPhive Drop' window in UTC.
    """
    clamped_offset = max(-720, min(840, int(tz_offset_minutes or 0)))
    offset_delta = timedelta(minutes=clamped_offset)
    utc_now = datetime.now(timezone.utc)
    local_now = utc_now + offset_delta

    today_5pm_local = local_now.replace(
        hour=AFTERPHIVE_RESET_HOUR_LOCAL,
        minute=0,
        second=0,
        microsecond=0,
    )
    if local_now >= today_5pm_local:
        cycle_start_local = today_5pm_local
    else:
        cycle_start_local = today_5pm_local - timedelta(days=1)

    next_reset_local = cycle_start_local + timedelta(days=1)
    cycle_start_utc = cycle_start_local - offset_delta
    next_reset_utc = next_reset_local - offset_delta
    seconds_until_reset = max(0, int((next_reset_utc - utc_now).total_seconds()))
    return (cycle_start_utc, next_reset_utc, seconds_until_reset)


def _parse_iso_utc(raw: Any) -> Optional[datetime]:
    val = str(raw or "").strip()
    if not val:
        return None
    try:
        dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


async def get_daily_likes_status(
    user_id: str,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    """
    O(1) Zero-Cron Lazy 5:00 PM Quota Engine (Timezone-Spoof Resistant):
    Reads (daily_likes_used, likes_window_id, likes_reset_at_utc) from user doc.
    Once a 24h cycle begins, likes_reset_at_utc pins the active cycle in real UTC wall-clock time
    so spoofing X-Timezone-Offset-Minutes (-720 <-> +840) can never reset or ping-pong quota early.
    """
    utc_now = datetime.now(timezone.utc)
    user_doc = await users_collection.find_one({"id": user_id})
    stored_win = int((user_doc or {}).get("likes_window_id") or 0)
    stored_reset_utc = _parse_iso_utc((user_doc or {}).get("likes_reset_at_utc"))

    if stored_reset_utc is not None and utc_now < stored_reset_utc:
        used_in_cycle = max(0, int((user_doc or {}).get("daily_likes_used") or 0))
        seconds_until_reset = max(0, int((stored_reset_utc - utc_now).total_seconds()))
        pinned_tz = int((user_doc or {}).get("likes_tz_offset", tz_offset_minutes) or 0)
        win_id = stored_win if stored_win > 0 else current_5pm_window_id(pinned_tz)
        return {
            "daily_likes_limit": DAILY_LIKES_LIMIT,
            "daily_likes_used": used_in_cycle,
            "daily_likes_remaining": max(0, DAILY_LIKES_LIMIT - used_in_cycle),
            "likes_window_id": win_id,
            "next_reset_at": stored_reset_utc.isoformat(),
            "seconds_until_reset": seconds_until_reset,
        }

    cycle_start_utc, next_reset_utc, seconds_until_reset = afterphive_cycle_bounds_utc(
        tz_offset_minutes
    )
    if stored_reset_utc is not None and utc_now >= stored_reset_utc:
        # Prevent <=60s timezone alignment rollover loops: enforce >= 23h between consecutive resets!
        min_next_reset = max(
            stored_reset_utc + timedelta(hours=23),
            utc_now + timedelta(hours=12),
        )
        while next_reset_utc < min_next_reset:
            next_reset_utc += timedelta(days=1)
        cycle_start_utc = stored_reset_utc
        seconds_until_reset = max(0, int((next_reset_utc - utc_now).total_seconds()))
    win_id = current_5pm_window_id(tz_offset_minutes)

    if stored_win > 0:
        if stored_reset_utc is not None and utc_now >= stored_reset_utc:
            used_in_cycle = 0
        elif stored_reset_utc is None and win_id > stored_win:
            used_in_cycle = 0
        else:
            used_in_cycle = max(0, int((user_doc or {}).get("daily_likes_used") or 0))
    else:
        liked_docs = await swipes_collection.find(
            {"swiper_id": user_id, "action": {"$in": ["like", "spark"]}}
        ).to_list(length=500)
        used_in_cycle = 0
        for d in liked_docs:
            if d.get("is_invite_accept") or d.get("is_starter_seed"):
                continue
            created_dt = _parse_iso_utc(d.get("created_at"))
            if created_dt and created_dt >= cycle_start_utc:
                used_in_cycle += 1

    return {
        "daily_likes_limit": DAILY_LIKES_LIMIT,
        "daily_likes_used": used_in_cycle,
        "daily_likes_remaining": max(0, DAILY_LIKES_LIMIT - used_in_cycle),
        "likes_window_id": win_id,
        "next_reset_at": next_reset_utc.isoformat(),
        "seconds_until_reset": seconds_until_reset,
    }


def compute_compatibility(me: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
    """
    Weighted 4-pillar compatibility & anti-spam quality ranking:
      (shared_hobbies * 0.45) + (proximity * 0.25) + (availability * 0.15) + (completeness_reliability * 0.15)
    Prevents empty 0-bio / garbage-hobby spam accounts from ranking at 86% above genuine local players.
    """
    my_hobbies_raw = clean_hobby_list([str(h) for h in (me.get("hobbies") or [])])
    cand_hobbies_raw = clean_hobby_list([str(h) for h in (candidate.get("hobbies") or [])])

    my_lower = {h.lower(): h for h in my_hobbies_raw}
    shared_hobbies: List[str] = [h for h in cand_hobbies_raw if h.lower() in my_lower]

    my_avail = set(me.get("availability") or [])
    shared_avail = [slot for slot in (candidate.get("availability") or []) if slot in my_avail]

    my_city = (me.get("city") or "").strip()
    cand_city = (candidate.get("city") or "").strip()
    city_tier, distance_km, distance_label = compute_city_proximity(my_city, cand_city)
    same_city = city_tier == 0

    my_area = extract_neighborhood(my_city).lower()
    cand_area = extract_neighborhood(cand_city).lower()
    same_area = bool(same_city and my_area and cand_area and my_area == cand_area)

    # 1. Shared hobbies pillar (0.45)
    n_shared = len(shared_hobbies)
    if n_shared >= 3:
        hobbies_score = 1.0
    elif n_shared == 2:
        hobbies_score = 0.88
    elif n_shared == 1:
        hobbies_score = 0.70
    else:
        hobbies_score = 0.15

    # 2. Neighborhood & city proximity pillar (0.25)
    if same_area:
        proximity_score = 1.0
    elif same_city:
        proximity_score = 0.92
    elif city_tier == 1:
        if distance_km <= 250:
            proximity_score = 0.68
        elif distance_km <= 1000:
            proximity_score = 0.48
        else:
            proximity_score = 0.32
    else:
        proximity_score = 0.25

    # 3. Availability overlap pillar (0.15)
    if len(shared_avail) >= 2:
        avail_score = 1.0
    elif len(shared_avail) == 1:
        avail_score = 0.80
    else:
        avail_score = 0.25

    # 4. Profile completeness & Show-Up reliability pillar (0.15)
    bio_len = len((candidate.get("bio") or "").strip())
    has_photo = len(candidate.get("photos") or []) > 0
    verified_meetups = int(candidate.get("verified_meetups_count") or 0)
    show_ups = int(candidate.get("show_up_count") or 0)
    canon_hobbies = sum(1 for h in cand_hobbies_raw if h.lower() in CANONICAL_HOBBY_NAMES)

    quality_score = 0.0
    if bio_len >= 24:
        quality_score += 0.45
    elif bio_len >= 8:
        quality_score += 0.22
    if has_photo or verified_meetups > 0:
        quality_score += 0.30
    if canon_hobbies >= 2:
        quality_score += 0.15
    elif canon_hobbies == 1:
        quality_score += 0.08
    if verified_meetups >= 2 and (show_ups / max(1, verified_meetups)) >= 0.85:
        quality_score += 0.10
    quality_score = min(1.0, quality_score)

    weighted = (
        (hobbies_score * 0.45)
        + (proximity_score * 0.25)
        + (avail_score * 0.15)
        + (quality_score * 0.15)
    )
    score = int(round(44 + weighted * 53))
    if me.get("skill_level") and me.get("skill_level") == candidate.get("skill_level"):
        score += 2

    # Anti-spam ceiling: incomplete 0-bio, 0-photo, 0-meetup profiles never receive high 80%+ badges
    is_incomplete_profile = (bio_len < 8 and not has_photo and verified_meetups == 0)
    if is_incomplete_profile:
        score = min(score, 66)

    score = max(45, min(99, score))

    reasons: List[str] = []
    if shared_hobbies:
        if len(shared_hobbies) == 1:
            reasons.append(f"Both into {shared_hobbies[0]}")
        else:
            reasons.append(f"{len(shared_hobbies)} shared hobbies")
    if same_area and cand_area:
        reasons.append(f"Both in {extract_neighborhood(cand_city)}")
    elif same_city:
        city_short = (candidate.get("city") or "Nearby").split("·")[0].strip()
        reasons.append(f"In {city_short}")
    elif distance_label:
        reasons.append(distance_label)
    elif shared_avail:
        reasons.append(f"Free {shared_avail[0].split('(')[0].strip()}")

    if not reasons:
        reasons.append("Open to new After-5 buddies")

    return {
        "shared_hobbies": shared_hobbies,
        "shared_availability": shared_avail,
        "match_score": score,
        "profile_quality_score": round(quality_score, 2),
        "match_reason": " · ".join(reasons[:2]),
        "city_tier": city_tier,
        "distance_km": distance_km,
        "distance_label": distance_label,
    }


async def _get_blocked_ids(user_id: str) -> Set[str]:
    out: Set[str] = set()
    by_me = await blocks_collection.find({"blocker_id": user_id}).to_list(length=500)
    against_me = await blocks_collection.find({"blocked_id": user_id}).to_list(length=500)
    for doc in by_me:
        out.add(str(doc.get("blocked_id")))
    for doc in against_me:
        out.add(str(doc.get("blocker_id")))
    return out


async def get_discovery_feed(
    me: Dict[str, Any],
    hobby_filter: Optional[str] = None,
    city_filter: Optional[str] = None,
    limit: int = 35,
) -> List[Dict[str, Any]]:
    my_id = str(me["id"])
    await ensure_starter_likes_for_user(me)

    blocked_ids = await _get_blocked_ids(my_id)
    my_swipes = await swipes_collection.find({"swiper_id": my_id}).to_list(length=1000)
    swiped_ids = {str(s.get("target_id")) for s in my_swipes}

    incoming_swipes = await swipes_collection.find(
        {"target_id": my_id, "action": {"$in": ["like", "spark"]}}
    ).to_list(length=500)
    incoming_map = {str(s.get("swiper_id")): s for s in incoming_swipes}

    my_city_entry = resolve_city_entry(me.get("city") or "")
    my_city_base = (
        str(my_city_entry["city"])
        if my_city_entry
        else (me.get("city_base") or extract_base_city(me.get("city") or ""))
    )
    base_query: Dict[str, Any] = {
        "is_guest": {"$ne": True},
        "moderation_hidden": {"$ne": True},
    }
    if my_city_base:
        local_candidates = await users_collection.find(
            {**base_query, "city_base": my_city_base}
        ).to_list(length=350)
        other_candidates = await users_collection.find(
            {**base_query, "city_base": {"$ne": my_city_base}}
        ).to_list(length=350)
        seen_cids: Set[str] = set()
        all_candidates: List[Dict[str, Any]] = []
        for cand_doc in (*local_candidates, *other_candidates):
            doc_id = str(cand_doc.get("id") or cand_doc.get("_id") or "")
            if doc_id and doc_id not in seen_cids:
                seen_cids.add(doc_id)
                all_candidates.append(cand_doc)
    else:
        all_candidates = await users_collection.find(base_query).to_list(length=500)

    hobby_q = (hobby_filter or "").strip().lower()
    city_q = (city_filter or "").strip().lower()

    results: List[Dict[str, Any]] = []
    for cand in all_candidates:
        if cand.get("moderation_hidden") or cand.get("is_guest"):
            continue
        cid = str(cand.get("id") or cand.get("_id") or "")
        if not cid or cid == my_id or cid in swiped_ids or cid in blocked_ids:
            continue

        cand_hobbies = clean_hobby_list([str(h) for h in (cand.get("hobbies") or [])])
        if hobby_q and hobby_q != "all":
            if not any(hobby_q in h.lower() for h in cand_hobbies):
                continue

        if city_q:
            cand_city = (cand.get("city") or "").lower()
            if city_q not in cand_city:
                continue

        comp = compute_compatibility(me, cand)
        card = serialize_user(cand, include_private=False)
        card.update(comp)

        inc = incoming_map.get(cid)
        card["liked_you"] = bool(inc)
        card["incoming_spark_note"] = (inc.get("note") or "") if inc else ""
        results.append(card)

    # Rank strictly by:
    # 1. User's own city -> Nearest cities (50 km bands) -> Global
    # 2. Shared hobbies + Profile completeness quality gate (empty 0-bio spam accounts rank below complete players!)
    # 3. Live 'Free Tonight' spontaneous flare boost + incoming likes + weighted match_score
    results.sort(
        key=lambda c: (
            int(c.get("city_tier", 2)) == 0,
            int(c.get("city_tier", 2)) == 1,
            -int(float(c.get("distance_km", 99999.0)) // 50),
            len(c.get("shared_hobbies") or []) > 0,
            float(c.get("profile_quality_score") or 0.0) >= 0.35,
            bool(c.get("is_free_tonight")) and float(c.get("profile_quality_score") or 0.0) >= 0.35,
            not bool(c.get("is_demo")),
            bool(c.get("liked_you")),
            int(c.get("match_score") or 0),
        ),
        reverse=True,
    )
    return results[: max(1, min(limit, 60))]


async def ensure_direct_conversation_for_match(
    user_a: Dict[str, Any],
    user_b: Dict[str, Any],
    shared_hobbies: List[str],
) -> Dict[str, Any]:
    uid_a = str(user_a["id"])
    uid_b = str(user_b["id"])
    pair_key = ":".join(sorted([uid_a, uid_b]))

    existing = await conversations_collection.find_one({"type": "direct", "pair_key": pair_key})
    if existing:
        return existing

    conv_id = f"dm_{uuid.uuid4().hex[:20]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    primary_hobby = (
        shared_hobbies[0]
        if shared_hobbies
        else ((user_b.get("hobbies") or user_a.get("hobbies") or ["Hangout"])[0])
    )
    conv_doc: Dict[str, Any] = {
        "_id": conv_id,
        "id": conv_id,
        "type": "direct",
        "is_public": False,
        "pair_key": pair_key,
        "title": "",
        "hobby": primary_hobby,
        "shared_hobbies": shared_hobbies,
        "emoji": emoji_for_hobby(primary_hobby),
        "city": user_b.get("city") or user_a.get("city") or "Nearby",
        "description": "",
        "creator_id": uid_a,
        "member_ids": [uid_a, uid_b],
        "has_messages": False,
        "last_message_text": "",
        "last_message_at": now_iso,
        "last_read_at_by_user": {uid_a: now_iso},
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await conversations_collection.insert_one(conv_doc)
    return conv_doc


async def _append_system_or_opening_message(
    conversation_id: str,
    sender: Dict[str, Any],
    text: str,
) -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    msg_id = f"msg_{uuid.uuid4().hex[:20]}"
    msg_doc = {
        "_id": msg_id,
        "id": msg_id,
        "conversation_id": conversation_id,
        "sender_id": str(sender["id"]),
        "sender_name": sender.get("name") or "AfterPhiver",
        "sender_emoji": sender.get("avatar_emoji") or "⚡",
        "message_type": "text",
        "text": text,
        "plan": None,
        "created_at": now_iso,
    }
    await messages_collection.insert_one(msg_doc)
    await conversations_collection.update_one(
        {"id": conversation_id},
        {
            "$set": {
                "has_messages": True,
                "last_message_text": text,
                "last_message_at": now_iso,
                "updated_at": now_iso,
            }
        },
    )
    await ws_manager.broadcast(conversation_id, {"event": "message_created", "data": msg_doc})


async def perform_swipe(
    me: Dict[str, Any],
    req: SwipeRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    my_id = str(me["id"])
    target_id = req.target_user_id.strip()
    if not target_id or target_id == my_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid swipe target.",
        )

    if me.get("is_guest") and req.action in ("like", "spark"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to match and chat while keeping your hobbies!",
        )

    blocked_ids = await _get_blocked_ids(my_id)
    if target_id in blocked_ids:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Profile unavailable.",
        )

    target_user = await users_collection.find_one({"id": target_id})
    if not target_user or target_user.get("moderation_hidden") or target_user.get("is_guest"):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found.",
        )

    clamped_tz = max(-720, min(840, int(tz_offset_minutes or 0)))

    async with _get_user_swipe_lock(my_id):
        reverse_swipe = await swipes_collection.find_one(
            {"swiper_id": target_id, "target_id": my_id, "action": {"$in": ["like", "spark"]}}
        )
        is_accepting_invite = bool(reverse_swipe) and req.action in ("like", "spark")

        utc_now = datetime.now(timezone.utc)
        fresh_me = await users_collection.find_one({"id": my_id}) or me
        stored_reset_utc = _parse_iso_utc(fresh_me.get("likes_reset_at_utc"))
        stored_win = int(fresh_me.get("likes_window_id") or 0)

        if stored_reset_utc is not None and utc_now < stored_reset_utc:
            active_cycle_start_utc = stored_reset_utc - timedelta(days=1)
            active_next_reset_utc = stored_reset_utc
            active_tz = int(fresh_me.get("likes_tz_offset", clamped_tz) or 0)
            win_id = stored_win if stored_win > 0 else current_5pm_window_id(active_tz)
            in_pinned_cycle = True
        else:
            active_cycle_start_utc, active_next_reset_utc, _ = afterphive_cycle_bounds_utc(clamped_tz)
            if stored_reset_utc is not None:
                min_next_reset = max(
                    stored_reset_utc + timedelta(hours=23),
                    utc_now + timedelta(hours=12),
                )
                while active_next_reset_utc < min_next_reset:
                    active_next_reset_utc += timedelta(days=1)
                active_cycle_start_utc = stored_reset_utc
            win_id = max(stored_win + (1 if stored_reset_utc is not None else 0), current_5pm_window_id(clamped_tz))
            in_pinned_cycle = False

        should_increment_quota = False
        if req.action in ("like", "spark") and not is_accepting_invite:
            existing_swipe = await swipes_collection.find_one(
                {"swiper_id": my_id, "target_id": target_id}
            )
            existing_dt = _parse_iso_utc(existing_swipe.get("created_at")) if existing_swipe else None
            already_counted_in_cycle = bool(
                existing_swipe
                and existing_swipe.get("action") in ("like", "spark")
                and not existing_swipe.get("is_invite_accept")
                and existing_dt
                and existing_dt >= active_cycle_start_utc
            )
            if not already_counted_in_cycle:
                quota = await get_daily_likes_status(my_id, tz_offset_minutes=clamped_tz)
                if quota["daily_likes_remaining"] <= 0:
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail="All 10 free daily likes used — fresh likes reset at 5:00 PM (or join open Squads anytime!).",
                    )
                should_increment_quota = True

        now_iso = utc_now.isoformat()
        swipe_id = f"sw_{my_id}_{target_id}"
        note_clean = (req.note or "").strip()
        focus_clean = (req.hobby_focus or "").strip()

        await swipes_collection.update_one(
            {"swiper_id": my_id, "target_id": target_id},
            {
                "$set": {
                    "id": swipe_id,
                    "swiper_id": my_id,
                    "target_id": target_id,
                    "action": req.action,
                    "note": note_clean,
                    "hobby_focus": focus_clean,
                    "is_invite_accept": is_accepting_invite,
                    "window_id": win_id,
                    "created_at": now_iso,
                },
                "$setOnInsert": {"_id": swipe_id},
            },
            upsert=True,
        )

        if should_increment_quota:
            if in_pinned_cycle:
                await users_collection.update_one(
                    {"id": my_id},
                    {"$inc": {"daily_likes_used": 1}},
                )
            else:
                prior_status = await get_daily_likes_status(my_id, tz_offset_minutes=clamped_tz)
                new_used = 1 if stored_win > 0 else max(1, int(prior_status["daily_likes_used"]))
                await users_collection.update_one(
                    {"id": my_id},
                    {
                        "$set": {
                            "daily_likes_used": new_used,
                            "likes_window_id": win_id,
                            "likes_reset_at_utc": active_next_reset_utc.isoformat(),
                            "likes_tz_offset": clamped_tz,
                        }
                    },
                )

        quota_after = await get_daily_likes_status(my_id, tz_offset_minutes=clamped_tz)

    if req.action == "pass":
        return {
            "matched": False,
            "action": "pass",
            "target_user_id": target_id,
            **quota_after,
        }

    comp = compute_compatibility(me, target_user)
    shared_hobbies: List[str] = comp["shared_hobbies"]

    demo_reciprocates = bool(
        target_user.get("is_demo") and (len(shared_hobbies) > 0 or req.action == "spark")
    )

    is_mutual = bool(reverse_swipe) or demo_reciprocates
    if not is_mutual:
        sender_name = me.get("name") or "A hobby buddy"
        activity_hint = focus_clean or (shared_hobbies[0] if shared_hobbies else "an after-5 session")
        notify_user(
            target_id,
            title=f"New Play Invite from {sender_name}",
            body=note_clean if note_clean else f"Invited you to play {activity_hint}!",
            data={"type": "play_invite", "sender_id": my_id},
        )
        return {
            "matched": False,
            "action": req.action,
            "target_user_id": target_id,
            **quota_after,
        }

    pair_key = ":".join(sorted([my_id, target_id]))
    existing_match = await matches_collection.find_one({"pair_key": pair_key})
    conv = await ensure_direct_conversation_for_match(me, target_user, shared_hobbies)

    if not existing_match:
        match_id = f"mt_{uuid.uuid4().hex[:20]}"
        match_doc = {
            "_id": match_id,
            "id": match_id,
            "pair_key": pair_key,
            "user_ids": [my_id, target_id],
            "shared_hobbies": shared_hobbies,
            "match_score": comp["match_score"],
            "conversation_id": conv["id"],
            "created_at": now_iso,
        }
        await matches_collection.insert_one(match_doc)
    else:
        match_doc = existing_match

    existing_msg_count = await messages_collection.count_documents({"conversation_id": conv["id"]})
    if existing_msg_count == 0:
        if reverse_swipe and (reverse_swipe.get("note") or "").strip():
            await _append_system_or_opening_message(
                conv["id"], target_user, str(reverse_swipe["note"]).strip()
            )
        if note_clean:
            await _append_system_or_opening_message(conv["id"], me, note_clean)

    partner_card = serialize_user(target_user, include_private=False)
    partner_card.update(comp)

    notify_user(
        target_id,
        title=f"It's a Match with {me.get('name') or 'a new buddy'}!",
        body=f"Matched on {shared_hobbies[0] if shared_hobbies else 'AfterPhive'} — plan a session after 5!",
        data={"type": "match", "conversation_id": conv["id"]},
    )

    return {
        "matched": True,
        "action": req.action,
        "conversation_id": conv["id"],
        "match_id": match_doc["id"],
        "shared_hobbies": shared_hobbies,
        "match_score": comp["match_score"],
        "partner": partner_card,
        **quota_after,
    }


async def rewind_last_pass(me: Dict[str, Any]) -> Dict[str, Any]:
    """Free perk: Undo the most recent 'pass' swipe."""
    my_id = str(me["id"])
    passes = (
        await swipes_collection.find({"swiper_id": my_id, "action": "pass"})
        .sort("created_at", -1)
        .limit(1)
        .to_list(length=1)
    )
    if not passes:
        return {"rewound": False, "message": "No skipped profiles to rewind."}

    last_pass = passes[0]
    restored_id = str(last_pass["target_id"])
    await swipes_collection.delete_one({"swiper_id": my_id, "target_id": restored_id})
    restored_user = await users_collection.find_one({"id": restored_id})
    blocked_ids = await _get_blocked_ids(my_id)
    card = None
    if (
        restored_user
        and not restored_user.get("moderation_hidden")
        and not restored_user.get("is_guest")
        and restored_id not in blocked_ids
    ):
        card = serialize_user(restored_user)
        card.update(compute_compatibility(me, restored_user))
        incoming = await swipes_collection.find_one(
            {"swiper_id": restored_id, "target_id": my_id, "action": {"$in": ["like", "spark"]}}
        )
        card["liked_you"] = bool(incoming)
        card["incoming_spark_note"] = (incoming.get("note") or "") if incoming else ""
    return {
        "rewound": True,
        "restored_profile": card,
    }


async def reset_passed_profiles(me: Dict[str, Any]) -> Dict[str, Any]:
    """Free perk: Clear all 'pass' swipes so skipped profiles re-enter the deck."""
    my_id = str(me["id"])
    res = await swipes_collection.delete_many({"swiper_id": my_id, "action": "pass"})
    return {"reset_count": res.deleted_count}


async def reset_demo_profiles_for_testing(
    me: Dict[str, Any],
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    """Gated pre-launch testing helper: disabled automatically in production or when SEED_DEMO_PROFILES=false."""
    is_prod = (os.getenv("ENVIRONMENT") or "development").strip().lower() == "production"
    if is_prod or not is_demo_seeding_enabled():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Demo reset endpoint is disabled.",
        )
    my_id = str(me["id"])
    await seed_starter_community_if_enabled()

    fresh_me = await users_collection.find_one({"id": my_id}) or me
    stored_reset_utc = _parse_iso_utc(fresh_me.get("likes_reset_at_utc"))
    if stored_reset_utc is not None and datetime.now(timezone.utc) < stored_reset_utc:
        cycle_start_utc = stored_reset_utc - timedelta(days=1)
    else:
        cycle_start_utc, _, _ = afterphive_cycle_bounds_utc(tz_offset_minutes)

    stats = await reset_demo_swipes_for_user(me, cycle_start_utc=cycle_start_utc)
    refund = int(stats.get("refunded_demo_likes") or 0)
    if refund > 0:
        current_used = max(0, int(fresh_me.get("daily_likes_used") or 0))
        await users_collection.update_one(
            {"id": my_id},
            {"$set": {"daily_likes_used": max(0, current_used - refund)}},
        )
    quota = await get_daily_likes_status(my_id, tz_offset_minutes=tz_offset_minutes)
    return {"reset_count": stats["restored_count"], **quota}


async def get_who_liked_you(me: Dict[str, Any]) -> List[Dict[str, Any]]:
    """100% Free 'Who Wants to Play With You' — users who already swiped right on you."""
    my_id = str(me["id"])
    await ensure_starter_likes_for_user(me)

    blocked_ids = await _get_blocked_ids(my_id)
    my_swipes = await swipes_collection.find({"swiper_id": my_id}).to_list(length=1000)
    already_acted = {str(s.get("target_id")) for s in my_swipes}

    incoming = (
        await swipes_collection.find(
            {"target_id": my_id, "action": {"$in": ["like", "spark"]}}
        )
        .sort("created_at", -1)
        .to_list(length=100)
    )

    out: List[Dict[str, Any]] = []
    for sw in incoming:
        sid = str(sw.get("swiper_id") or "")
        if not sid or sid in already_acted or sid in blocked_ids:
            continue
        u = await users_collection.find_one({"id": sid})
        if not u or u.get("moderation_hidden"):
            continue
        card = serialize_user(u)
        card.update(compute_compatibility(me, u))
        card["liked_you"] = True
        card["incoming_action"] = sw.get("action", "like")
        card["incoming_spark_note"] = sw.get("note") or ""
        card["hobby_focus"] = sw.get("hobby_focus") or ""
        out.append(card)
    return out


async def list_user_matches(me: Dict[str, Any]) -> List[Dict[str, Any]]:
    my_id = str(me["id"])
    await ensure_starter_likes_for_user(me)
    blocked_ids = await _get_blocked_ids(my_id)
    matches = (
        await matches_collection.find({"user_ids": my_id})
        .sort("created_at", -1)
        .to_list(length=200)
    )
    items: List[Dict[str, Any]] = []
    for m in matches:
        uids = [str(x) for x in (m.get("user_ids") or [])]
        partner_id = next((x for x in uids if x != my_id), None)
        if not partner_id or partner_id in blocked_ids:
            continue
        partner_doc = await users_collection.find_one({"id": partner_id})
        if not partner_doc or partner_doc.get("moderation_hidden"):
            continue
        partner_card = serialize_user(partner_doc)
        partner_card.update(compute_compatibility(me, partner_doc))
        conv_id = str(m.get("conversation_id") or "")
        has_msgs = False
        if conv_id:
            first_msg = await messages_collection.find_one({"conversation_id": conv_id})
            has_msgs = first_msg is not None
        items.append(
            {
                "match_id": m.get("id"),
                "conversation_id": conv_id,
                "has_messages": has_msgs,
                "shared_hobbies": m.get("shared_hobbies") or partner_card.get("shared_hobbies") or [],
                "match_score": m.get("match_score") or partner_card.get("match_score"),
                "created_at": m.get("created_at"),
                "partner": partner_card,
            }
        )
    return items
