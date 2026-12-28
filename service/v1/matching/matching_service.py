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
from service.v1.hobbies.catalog import emoji_for_hobby, serialize_user
from service.v1.location.cities import compute_city_proximity
from service.v1.notifications.push_service import notify_user
from service.v1.realtime.ws_manager import ws_manager
from service.v1.seed.demo_seed import (
    ensure_starter_likes_for_user,
    reset_demo_swipes_for_user,
    seed_starter_community_if_enabled,
)


DAILY_LIKES_LIMIT = 10
AFTERPHIVE_RESET_HOUR_LOCAL = 17  # 5:00 PM local time ("AfterPhive Drop")


class SwipeRequest(BaseModel):
    target_user_id: str
    action: str = Field(..., pattern="^(pass|like|spark)$")
    note: Optional[str] = Field(default=None, max_length=240)
    hobby_focus: Optional[str] = Field(default=None, max_length=50)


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
    Count outgoing 'like'/'spark' swipes in the current 5:00 PM local AfterPhive cycle.
    Passes and accepting incoming Play Invites are always free.
    """
    cycle_start_utc, next_reset_utc, seconds_until_reset = afterphive_cycle_bounds_utc(
        tz_offset_minutes
    )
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
        "next_reset_at": next_reset_utc.isoformat(),
        "seconds_until_reset": seconds_until_reset,
    }


def compute_compatibility(me: Dict[str, Any], candidate: Dict[str, Any]) -> Dict[str, Any]:
    my_hobbies_raw: List[str] = [str(h).strip() for h in (me.get("hobbies") or []) if str(h).strip()]
    cand_hobbies_raw: List[str] = [str(h).strip() for h in (candidate.get("hobbies") or []) if str(h).strip()]

    my_lower = {h.lower(): h for h in my_hobbies_raw}
    shared_hobbies: List[str] = [h for h in cand_hobbies_raw if h.lower() in my_lower]

    my_avail = set(me.get("availability") or [])
    cand_avail = set(candidate.get("availability") or [])
    shared_avail = [slot for slot in (candidate.get("availability") or []) if slot in my_avail]

    my_city = (me.get("city") or "").strip()
    cand_city = (candidate.get("city") or "").strip()
    city_tier, distance_km, distance_label = compute_city_proximity(my_city, cand_city)
    same_city = city_tier == 0

    # Base score + weighted boosts
    score = 48
    if shared_hobbies:
        score += min(34, 16 + (len(shared_hobbies) - 1) * 9)
    if shared_avail:
        score += min(10, 6 + (len(shared_avail) - 1) * 4)
    if same_city:
        score += 8
    elif city_tier == 1 and distance_km <= 250:
        score += 4
    if me.get("skill_level") and me.get("skill_level") == candidate.get("skill_level"):
        score += 4
    score = max(45, min(99, score))

    reasons: List[str] = []
    if shared_hobbies:
        if len(shared_hobbies) == 1:
            reasons.append(f"Both into {shared_hobbies[0]}")
        else:
            reasons.append(f"{len(shared_hobbies)} shared hobbies")
    if same_city:
        city_short = (candidate.get("city") or "Nearby").split("·")[0].strip()
        reasons.append(f"Near {city_short}")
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

    # Check incoming likes so we can highlight if someone sent a Spark Note!
    incoming_swipes = await swipes_collection.find(
        {"target_id": my_id, "action": {"$in": ["like", "spark"]}}
    ).to_list(length=500)
    incoming_map = {str(s.get("swiper_id")): s for s in incoming_swipes}

    all_candidates = await users_collection.find({}).to_list(length=300)
    hobby_q = (hobby_filter or "").strip().lower()
    city_q = (city_filter or "").strip().lower()

    results: List[Dict[str, Any]] = []
    for cand in all_candidates:
        cid = str(cand.get("id") or cand.get("_id") or "")
        if not cid or cid == my_id or cid in swiped_ids or cid in blocked_ids:
            continue

        cand_hobbies = [str(h) for h in (cand.get("hobbies") or [])]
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

    # Rank strictly by: User's own city -> Nearest cities (50 km distance bands) -> All cities,
    # and within each geographic band prioritize shared hobbies, real users, and compatibility score!
    results.sort(
        key=lambda c: (
            int(c.get("city_tier", 2)) == 0,
            int(c.get("city_tier", 2)) == 1,
            -int(float(c.get("distance_km", 99999.0)) // 50),
            len(c.get("shared_hobbies") or []) > 0,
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

    # Guests can browse and pass freely, but must sign in with Google or Email to match or send notes!
    if me.get("is_guest") and req.action in ("like", "spark"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to match and chat while keeping your hobbies!",
        )

    target_user = await users_collection.find_one({"id": target_id})
    if not target_user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Profile not found.",
        )

    # Check if target already liked/sparked me (accepting an incoming invite is ALWAYS free!)
    reverse_swipe = await swipes_collection.find_one(
        {"swiper_id": target_id, "target_id": my_id, "action": {"$in": ["like", "spark"]}}
    )
    is_accepting_invite = bool(reverse_swipe) and req.action in ("like", "spark")

    # Enforce 10 daily likes limit (resets at 5:00 PM local time!) ONLY on outgoing 'like' / 'spark' swipes
    if req.action in ("like", "spark") and not is_accepting_invite:
        cycle_start_utc, _, _ = afterphive_cycle_bounds_utc(tz_offset_minutes)
        existing_swipe = await swipes_collection.find_one(
            {"swiper_id": my_id, "target_id": target_id}
        )
        existing_dt = _parse_iso_utc(existing_swipe.get("created_at")) if existing_swipe else None
        already_counted_in_cycle = bool(
            existing_swipe
            and existing_swipe.get("action") in ("like", "spark")
            and not existing_swipe.get("is_invite_accept")
            and existing_dt
            and existing_dt >= cycle_start_utc
        )
        if not already_counted_in_cycle:
            quota = await get_daily_likes_status(my_id, tz_offset_minutes=tz_offset_minutes)
            if quota["daily_likes_remaining"] <= 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="You've used all 10 daily likes! 10 fresh likes drop at 5:00 PM.",
                )

    now_iso = datetime.now(timezone.utc).isoformat()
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
                "created_at": now_iso,
            }
        },
        upsert=True,
    )

    quota_after = await get_daily_likes_status(my_id, tz_offset_minutes=tz_offset_minutes)

    if req.action == "pass":
        return {
            "matched": False,
            "action": "pass",
            "target_user_id": target_id,
            **quota_after,
        }

    comp = compute_compatibility(me, target_user)
    shared_hobbies: List[str] = comp["shared_hobbies"]

    # Starter demo profiles reciprocate when sharing a hobby or on a Spark invite so solo users can test full 1-on-1 chat!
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

    # Record match idempotently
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

    # Drop any Spark opening notes into the 1-on-1 conversation (regular Likes start with 0 messages!)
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
    await swipes_collection.delete_one({"swiper_id": my_id, "target_id": last_pass["target_id"]})
    restored_user = await users_collection.find_one({"id": last_pass["target_id"]})
    card = None
    if restored_user:
        card = serialize_user(restored_user)
        card.update(compute_compatibility(me, restored_user))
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
    """Pre-launch testing perk: Reload fake/demo profiles back into the swipe deck."""
    await seed_starter_community_if_enabled()
    stats = await reset_demo_swipes_for_user(me)
    quota = await get_daily_likes_status(str(me["id"]), tz_offset_minutes=tz_offset_minutes)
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
        if not u:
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
        if not partner_doc:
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
