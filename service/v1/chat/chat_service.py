import asyncio
import hashlib
import html
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from config.db.mongo_db import (
    blocks_collection,
    conversations_collection,
    group_invites_collection,
    matches_collection,
    messages_collection,
    users_collection,
    vouch_events_collection,
)
from service.v1.hobbies.catalog import (
    emoji_for_hobby,
    normalize_hobby_tag,
    serialize_user,
)
from service.v1.location.cities import compute_city_proximity, normalize_city_display
from service.v1.matching.matching_service import compute_compatibility
from service.v1.notifications.push_service import (
    notify_user,
    should_notify_direct_member,
    should_notify_group_member,
)
from service.v1.realtime.ws_manager import ws_manager
from service.v1.seed.demo_seed import seed_starter_community_if_enabled

# Per-plan & per-group atomic asyncio locks preventing court/squad overbooking under concurrent taps
_PLAN_RSVP_LOCKS: Dict[str, asyncio.Lock] = {}
_GROUP_JOIN_LOCKS: Dict[str, asyncio.Lock] = {}


def _get_plan_lock(message_id: str) -> asyncio.Lock:
    lock = _PLAN_RSVP_LOCKS.get(message_id)
    if lock is None:
        if len(_PLAN_RSVP_LOCKS) > 4096:
            unlocked_keys = [k for k, lk in _PLAN_RSVP_LOCKS.items() if not lk.locked()]
            for k in unlocked_keys[:2048]:
                _PLAN_RSVP_LOCKS.pop(k, None)
        lock = asyncio.Lock()
        _PLAN_RSVP_LOCKS[message_id] = lock
    return lock


def _get_group_lock(group_id: str) -> asyncio.Lock:
    lock = _GROUP_JOIN_LOCKS.get(group_id)
    if lock is None:
        if len(_GROUP_JOIN_LOCKS) > 4096:
            unlocked_keys = [k for k, lk in _GROUP_JOIN_LOCKS.items() if not lk.locked()]
            for k in unlocked_keys[:2048]:
                _GROUP_JOIN_LOCKS.pop(k, None)
        lock = asyncio.Lock()
        _GROUP_JOIN_LOCKS[group_id] = lock
    return lock


async def _get_quarantined_user_ids() -> Set[str]:
    docs = await users_collection.find({"moderation_hidden": True}).to_list(length=1000)
    return {str(d.get("id") or d.get("_id")) for d in docs if (d.get("id") or d.get("_id"))}


def get_public_share_base_url() -> str:
    return (
        os.getenv("PUBLIC_SHARE_BASE_URL")
        or "https://afterphive-backend.onrender.com"
    ).strip().rstrip("/")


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


def _format_12h_time(local_dt: datetime) -> str:
    hour12 = local_dt.hour % 12 or 12
    ampm = "PM" if local_dt.hour >= 12 else "AM"
    return f"{hour12}:{local_dt.minute:02d} {ampm}"


def format_dynamic_schedule(
    starts_at_raw: Optional[str],
    fallback_text: str = "",
    recurrence_rule: str = "",
    venue_name: str = "",
    tz_offset_minutes: int = 0,
    include_venue: bool = True,
) -> str:
    """
    Converts UTC ISO-8601 timestamps + optional recurrence rules into live, non-rotting labels
    ('Tonight · 6:30 PM', 'Tomorrow · 7:30 PM', 'Every Tue & Thu · 6:30 PM', 'Ended · Dec 27')
    in the viewer's local timezone. Never gets stuck on literal 'Today · 6:30 PM' days later!
    """
    clamped_offset = max(-720, min(840, int(tz_offset_minutes or 0)))
    offset_delta = timedelta(minutes=clamped_offset)
    now_utc = datetime.now(timezone.utc)
    now_local = now_utc + offset_delta

    rec_clean = (recurrence_rule or "").strip()
    ven_clean = (venue_name or "").strip()
    dt_utc = _parse_iso_utc(starts_at_raw)

    base_label = ""
    if dt_utc is not None:
        target_local = dt_utc + offset_delta
        time_str = _format_12h_time(target_local)
        day_delta = (target_local.date() - now_local.date()).days

        if dt_utc < now_utc - timedelta(hours=2):
            if rec_clean:
                base_label = f"{rec_clean} · {time_str}" if time_str not in rec_clean else rec_clean
            else:
                month_day = target_local.strftime("%b %d").replace(" 0", " ")
                base_label = f"Ended · {month_day}, {time_str}"
        elif day_delta == 0:
            day_prefix = "Tonight" if target_local.hour >= 16 else "Today"
            base_label = f"{day_prefix} · {time_str}"
        elif day_delta == 1:
            base_label = f"Tomorrow · {time_str}"
        elif 1 < day_delta <= 6:
            weekday = target_local.strftime("%a")
            base_label = f"{weekday} · {time_str}"
        else:
            month_day = target_local.strftime("%a, %b %d").replace(" 0", " ")
            base_label = f"{month_day} · {time_str}"
    elif rec_clean:
        base_label = rec_clean
    else:
        fb = (fallback_text or "").strip()
        # Prevent stale legacy free-text "Today ..." if no starts_at was provided
        if fb.lower().startswith("today"):
            fb = "Evening" + fb[5:]
        base_label = fb

    if include_venue and ven_clean and ven_clean.lower() not in base_label.lower():
        if base_label:
            return f"{base_label} @ {ven_clean}"
        return f"@ {ven_clean}"
    return base_label


class CreateGroupRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=80)
    hobby: str = Field(..., min_length=1, max_length=50)
    city: Optional[str] = Field(default="Bengaluru", max_length=80)
    description: Optional[str] = Field(default="", max_length=300)
    next_session_text: Optional[str] = Field(default="", max_length=100)
    starts_at: Optional[str] = Field(default=None, max_length=64)
    recurrence_rule: Optional[str] = Field(default="", max_length=60)
    venue_name: Optional[str] = Field(default="", max_length=80)
    is_public: bool = Field(default=True)
    max_members: int = Field(default=20, ge=2, le=200)
    member_ids: List[str] = Field(default_factory=list)


class AddGroupMembersRequest(BaseModel):
    member_ids: List[str] = Field(..., min_length=1)


class GroupInviteRespondRequest(BaseModel):
    accept: bool = Field(default=True)


class PlanPayload(BaseModel):
    hobby: str = Field(..., min_length=1, max_length=50)
    title: str = Field(..., min_length=2, max_length=100)
    when_text: Optional[str] = Field(default="", max_length=80)
    starts_at: Optional[str] = Field(default=None, max_length=64)
    location_text: str = Field(default="TBD", max_length=120)
    skill_tag: Optional[str] = Field(default="", max_length=40)
    max_spots: Optional[int] = Field(default=None, ge=2, le=200)


class VouchPlanRequest(BaseModel):
    attended_user_ids: List[str] = Field(..., min_length=1, max_length=50)


class SetNotificationModeRequest(BaseModel):
    mode: str = Field(..., pattern="^(plans_only|all|muted)$")


class SendMessageRequest(BaseModel):
    text: Optional[str] = Field(default="", max_length=2000)
    message_type: str = Field(default="text", pattern="^(text|plan)$")
    plan: Optional[PlanPayload] = None
    client_message_id: Optional[str] = Field(default=None, max_length=64)


class StartDirectChatRequest(BaseModel):
    target_user_id: str


async def _get_blocked_ids(user_id: str) -> Set[str]:
    out: Set[str] = set()
    by_me = await blocks_collection.find({"blocker_id": user_id}).to_list(length=500)
    against_me = await blocks_collection.find({"blocked_id": user_id}).to_list(length=500)
    for doc in by_me:
        out.add(str(doc.get("blocked_id")))
    for doc in against_me:
        out.add(str(doc.get("blocker_id")))
    return out


def _refresh_plan_dict(plan_raw: Dict[str, Any], tz_offset_minutes: int = 0) -> Dict[str, Any]:
    plan = dict(plan_raw)
    short_code = str(plan.get("short_code") or "").strip()
    if short_code and not plan.get("share_url"):
        plan["share_url"] = f"{get_public_share_base_url()}/plan/{short_code}"
    starts_at = str(plan.get("starts_at") or "").strip()
    if starts_at:
        plan["when_text"] = format_dynamic_schedule(
            starts_at,
            fallback_text=str(plan.get("when_text") or ""),
            tz_offset_minutes=tz_offset_minutes,
            include_venue=False,
        )
        dt_utc = _parse_iso_utc(starts_at)
        now_utc = datetime.now(timezone.utc)
        plan["is_vouch_ready"] = bool(dt_utc and now_utc >= dt_utc + timedelta(minutes=30))
        plan["is_past"] = bool(dt_utc and now_utc >= dt_utc + timedelta(hours=2))
    else:
        plan.setdefault("is_vouch_ready", False)
        plan.setdefault("is_past", False)
    plan.setdefault("vouched_user_ids", [])
    plan.setdefault("vouched_by_user_ids", [])
    return plan


async def _hydrate_conversation(
    conv: Dict[str, Any],
    viewer: Dict[str, Any],
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    viewer_id = str(viewer["id"])
    member_ids = [str(uid) for uid in (conv.get("member_ids") or [])]

    members_docs = await users_collection.find({"id": {"$in": member_ids[:12]}}).to_list(length=12)
    members_map = {
        str(u["id"]): serialize_user(u)
        for u in members_docs
        if not u.get("moderation_hidden")
    }
    member_previews = [members_map[uid] for uid in member_ids if uid in members_map]

    conv_type = conv.get("type") or "direct"
    title = conv.get("title") or ""
    emoji = conv.get("emoji") or emoji_for_hobby(conv.get("hobby") or "")
    partner: Optional[Dict[str, Any]] = None

    if conv_type == "direct":
        other_id = next((uid for uid in member_ids if uid != viewer_id), None)
        if other_id:
            if other_id in members_map:
                partner = members_map[other_id]
            else:
                other_doc = await users_collection.find_one({"id": other_id})
                if other_doc:
                    partner = serialize_user(other_doc)
        if partner:
            title = partner["name"]
            emoji = partner["avatar_emoji"]

    viewer_hobbies_lower = {h.lower() for h in (viewer.get("hobbies") or [])}
    group_hobby = (conv.get("hobby") or "").strip()
    matches_my_hobby = group_hobby.lower() in viewer_hobbies_lower

    city_str = conv.get("city") or "Nearby"
    city_tier, distance_km, distance_label = compute_city_proximity(
        viewer.get("city") or "",
        city_str,
    )

    muted_ids = {str(x) for x in (conv.get("muted_user_ids") or [])}
    all_alerts_ids = {str(x) for x in (conv.get("all_alerts_user_ids") or [])}
    if viewer_id in muted_ids:
        notif_mode = "muted"
    elif conv_type == "direct" or viewer_id in all_alerts_ids:
        notif_mode = "all"
    else:
        notif_mode = "plans_only"

    if conv_type == "group":
        has_messages = True
    elif "has_messages" in conv:
        has_messages = bool(conv.get("has_messages"))
    else:
        first_msg = await messages_collection.find_one({"conversation_id": str(conv["id"])})
        has_messages = first_msg is not None

    # Dynamic live schedule formatting (never stuck on stale 'Today · 6:30 PM')
    starts_at_str = str(conv.get("starts_at") or "")
    recurrence_str = str(conv.get("recurrence_rule") or "")
    venue_str = str(conv.get("venue_name") or "")
    schedule_only = format_dynamic_schedule(
        starts_at_str or None,
        fallback_text=str(conv.get("next_session_text") or ""),
        recurrence_rule=recurrence_str,
        venue_name="",
        tz_offset_minutes=tz_offset_minutes,
        include_venue=False,
    )
    dynamic_next_session = format_dynamic_schedule(
        starts_at_str or None,
        fallback_text=str(conv.get("next_session_text") or ""),
        recurrence_rule=recurrence_str,
        venue_name=venue_str,
        tz_offset_minutes=tz_offset_minutes,
        include_venue=True,
    )

    # Server-persisted read cursor & accurate unread count across cold restarts
    is_member = viewer_id in member_ids
    last_message_at = str(conv.get("last_message_at") or conv.get("created_at") or "")
    read_map = conv.get("last_read_at_by_user") or {}
    last_read_iso = str(read_map.get(viewer_id) or "")

    unread_count = 0
    if is_member and has_messages:
        if last_read_iso and last_message_at and last_message_at <= last_read_iso:
            unread_count = 0
        else:
            blocked_for_unread = await _get_blocked_ids(viewer_id)
            excluded_senders = list(blocked_for_unread | {viewer_id})
            q_unread: Dict[str, Any] = {
                "conversation_id": str(conv["id"]),
                "sender_id": {"$nin": excluded_senders},
                "message_type": {"$ne": "system"},
                "moderation_hidden": {"$ne": True},
                "reported_by_user_ids": {"$nin": [viewer_id]},
            }
            if last_read_iso:
                q_unread["created_at"] = {"$gt": last_read_iso}
            unread_count = min(99, await messages_collection.count_documents(q_unread))

    return {
        "id": str(conv["id"]),
        "type": conv_type,
        "is_public": bool(conv.get("is_public", False)),
        "has_messages": has_messages,
        "unread_count": unread_count,
        "title": title or "Hobby Chat",
        "hobby": group_hobby,
        "shared_hobbies": conv.get("shared_hobbies") or ([group_hobby] if group_hobby else []),
        "emoji": emoji,
        "city": city_str,
        "city_tier": city_tier,
        "distance_km": distance_km,
        "distance_label": distance_label,
        "notification_mode": notif_mode,
        "description": conv.get("description") or "",
        "next_session_text": dynamic_next_session,
        "schedule_label": schedule_only,
        "starts_at": starts_at_str,
        "recurrence_rule": recurrence_str,
        "venue_name": venue_str,
        "max_members": int(conv.get("max_members") or 20),
        "member_count": len(member_ids),
        "member_ids": member_ids,
        "is_member": is_member,
        "matches_my_hobby": matches_my_hobby,
        "creator_id": str(conv.get("creator_id") or ""),
        "partner": partner,
        "members_preview": member_previews[:6],
        "last_message_text": conv.get("last_message_text") or "",
        "last_message_at": last_message_at,
        "created_at": conv.get("created_at") or "",
    }


async def list_my_conversations(
    me: Dict[str, Any],
    kind: Optional[str] = None,
    tz_offset_minutes: int = 0,
) -> List[Dict[str, Any]]:
    my_id = str(me["id"])
    blocked_ids = await _get_blocked_ids(my_id)

    query: Dict[str, Any] = {"member_ids": my_id}
    if kind in ("direct", "group"):
        query["type"] = kind

    convs = (
        await conversations_collection.find(query)
        .sort("last_message_at", -1)
        .to_list(length=150)
    )

    out: List[Dict[str, Any]] = []
    for c in convs:
        if c.get("moderation_hidden") or my_id in (c.get("reported_by_user_ids") or []):
            continue
        if c.get("type") == "direct":
            others = [str(uid) for uid in (c.get("member_ids") or []) if str(uid) != my_id]
            if any(o in blocked_ids for o in others):
                continue
            if others:
                partner_doc = await users_collection.find_one({"id": others[0]})
                if not partner_doc or partner_doc.get("moderation_hidden"):
                    continue
        out.append(await _hydrate_conversation(c, me, tz_offset_minutes=tz_offset_minutes))
    return out


async def start_or_get_direct_chat(
    me: Dict[str, Any],
    target_user_id: str,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    if me.get("is_guest"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to start a chat.",
        )
    my_id = str(me["id"])
    target_id = target_user_id.strip()
    if not target_id or target_id == my_id:
        raise HTTPException(status_code=400, detail="Invalid target user.")

    blocked_ids = await _get_blocked_ids(my_id)
    if target_id in blocked_ids:
        raise HTTPException(status_code=403, detail="Cannot message a blocked user.")

    target = await users_collection.find_one({"id": target_id})
    if not target or target.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="User not found.")

    pair_key = ":".join(sorted([my_id, target_id]))
    mutual_match = await matches_collection.find_one({"pair_key": pair_key})
    if not mutual_match:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You can only start a 1-on-1 chat after a mutual match.",
        )

    my_lower = {h.lower(): h for h in (me.get("hobbies") or [])}
    shared = [h for h in (target.get("hobbies") or []) if h.lower() in my_lower]

    existing = await conversations_collection.find_one({"type": "direct", "pair_key": pair_key})
    if existing:
        return await _hydrate_conversation(existing, me, tz_offset_minutes=tz_offset_minutes)

    conv_id = f"dm_{uuid.uuid4().hex[:20]}"
    now_iso = datetime.now(timezone.utc).isoformat()
    primary = shared[0] if shared else ((target.get("hobbies") or ["Hangout"])[0])
    doc = {
        "_id": conv_id,
        "id": conv_id,
        "type": "direct",
        "is_public": False,
        "pair_key": pair_key,
        "title": "",
        "hobby": primary,
        "shared_hobbies": shared,
        "emoji": emoji_for_hobby(primary),
        "city": target.get("city") or me.get("city") or "Nearby",
        "description": "",
        "creator_id": my_id,
        "member_ids": [my_id, target_id],
        "has_messages": False,
        "last_message_text": "",
        "last_message_at": now_iso,
        "last_read_at_by_user": {my_id: now_iso},
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await conversations_collection.insert_one(doc)
    return await _hydrate_conversation(doc, me, tz_offset_minutes=tz_offset_minutes)


async def list_public_groups(
    me: Dict[str, Any],
    hobby_filter: Optional[str] = None,
    search_query: Optional[str] = None,
    tz_offset_minutes: int = 0,
) -> List[Dict[str, Any]]:
    my_id = str(me["id"])
    blocked_ids = await _get_blocked_ids(my_id)

    convs = (
        await conversations_collection.find({"type": "group", "is_public": True})
        .sort("last_message_at", -1)
        .to_list(length=100)
    )
    if not convs:
        await seed_starter_community_if_enabled()
        convs = (
            await conversations_collection.find({"type": "group", "is_public": True})
            .sort("last_message_at", -1)
            .to_list(length=100)
        )

    hobby_q = (hobby_filter or "").strip().lower()
    q = (search_query or "").strip().lower()
    quarantined_uids = await _get_quarantined_user_ids()

    hydrated: List[Dict[str, Any]] = []
    for c in convs:
        if c.get("moderation_hidden") or my_id in (c.get("reported_by_user_ids") or []):
            continue
        creator_uid = str(c.get("creator_id") or "")
        if creator_uid in blocked_ids or creator_uid in quarantined_uids:
            continue
        if hobby_q and hobby_q != "all":
            if hobby_q not in (c.get("hobby") or "").lower():
                continue
        if q:
            haystack = " ".join(
                [
                    str(c.get("title") or ""),
                    str(c.get("hobby") or ""),
                    str(c.get("city") or ""),
                    str(c.get("venue_name") or ""),
                    str(c.get("description") or ""),
                ]
            ).lower()
            if q not in haystack:
                continue
        hydrated.append(await _hydrate_conversation(c, me, tz_offset_minutes=tz_offset_minutes))

    hydrated.sort(
        key=lambda g: (
            int(g.get("city_tier", 2)) == 0,
            int(g.get("city_tier", 2)) == 1,
            -int(float(g.get("distance_km", 99999.0)) // 50),
            bool(g.get("matches_my_hobby")),
            g.get("last_message_at") or "",
        ),
        reverse=True,
    )
    return hydrated


async def _create_opt_in_group_invites(
    inviter: Dict[str, Any],
    conv: Dict[str, Any],
    candidate_user_ids: List[str],
) -> List[str]:
    """
    Anti-Spam Mutual-Match Group Consent Engine:
    1. Verifies each invitee has an active mutual match with the inviter.
    2. Creates a pending opt-in Group Invite instead of forcibly injecting strangers into member_ids.
    """
    my_id = str(inviter["id"])
    inviter_name = inviter.get("name") or "A matched buddy"
    blocked_ids = await _get_blocked_ids(my_id)
    existing_members = {str(x) for x in (conv.get("member_ids") or [])}
    now_iso = datetime.now(timezone.utc).isoformat()
    group_id = str(conv["id"])

    invited: List[str] = []
    for raw_uid in candidate_user_ids:
        uid = (raw_uid or "").strip()
        if not uid or uid == my_id or uid in existing_members or uid in blocked_ids or uid in invited:
            continue

        pair_key = ":".join(sorted([my_id, uid]))
        mutual_match = await matches_collection.find_one({"pair_key": pair_key})
        if not mutual_match:
            continue

        target_user = await users_collection.find_one({"id": uid})
        if not target_user or target_user.get("moderation_hidden"):
            continue

        existing_inv = await group_invites_collection.find_one({"group_id": group_id, "invitee_id": uid})
        if existing_inv and existing_inv.get("status") == "declined":
            continue

        inv_id = f"ginv_{group_id}_{uid}"
        await group_invites_collection.update_one(
            {"group_id": group_id, "invitee_id": uid},
            {
                "$set": {
                    "id": inv_id,
                    "group_id": group_id,
                    "group_title": conv.get("title") or "Squad",
                    "hobby": conv.get("hobby") or "Hangout",
                    "emoji": conv.get("emoji") or "⚡",
                    "city": conv.get("city") or "Nearby",
                    "inviter_id": my_id,
                    "inviter_name": inviter_name,
                    "invitee_id": uid,
                    "status": "pending",
                    "created_at": now_iso,
                },
                "$setOnInsert": {"_id": inv_id},
            },
            upsert=True,
        )
        invited.append(uid)
        notify_user(
            uid,
            title=f"Squad Invite from {inviter_name}",
            body=f"Invited you to join '{conv.get('title') or 'Squad'}' ({conv.get('hobby') or 'AfterPhive'}).",
            data={"type": "group_invite", "group_id": group_id, "invite_id": inv_id},
        )
    return invited


async def create_group_conversation(
    me: Dict[str, Any],
    req: CreateGroupRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    if me.get("is_guest"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to create a group squad.",
        )
    my_id = str(me["id"])
    now_iso = datetime.now(timezone.utc).isoformat()
    conv_id = f"grp_{uuid.uuid4().hex[:20]}"

    hobby_clean = normalize_hobby_tag(req.hobby) or req.hobby.strip()
    city_clean = normalize_city_display(req.city or me.get("city") or "Bengaluru")
    venue_clean = (req.venue_name or "").strip()
    recurrence_clean = (req.recurrence_rule or "").strip()
    starts_at_clean = ""
    if req.starts_at:
        parsed_dt = _parse_iso_utc(req.starts_at)
        if parsed_dt:
            starts_at_clean = parsed_dt.isoformat()

    emoji = emoji_for_hobby(hobby_clean)
    welcome = f"{me.get('name', 'Someone')} created '{req.title.strip()}' for {hobby_clean}!"

    dynamic_sched = format_dynamic_schedule(
        starts_at_clean or None,
        fallback_text=(req.next_session_text or "").strip(),
        recurrence_rule=recurrence_clean,
        venue_name=venue_clean,
        tz_offset_minutes=tz_offset_minutes,
        include_venue=True,
    )

    conv_doc: Dict[str, Any] = {
        "_id": conv_id,
        "id": conv_id,
        "type": "group",
        "is_public": req.is_public,
        "title": req.title.strip(),
        "hobby": hobby_clean,
        "emoji": emoji,
        "city": city_clean,
        "description": (req.description or "").strip(),
        "next_session_text": dynamic_sched,
        "starts_at": starts_at_clean,
        "recurrence_rule": recurrence_clean,
        "venue_name": venue_clean,
        "max_members": req.max_members,
        "creator_id": my_id,
        "member_ids": [my_id],
        "last_message_text": welcome,
        "last_message_at": now_iso,
        "last_read_at_by_user": {my_id: now_iso},
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await conversations_collection.insert_one(conv_doc)

    msg_id = f"msg_{uuid.uuid4().hex[:20]}"
    await messages_collection.insert_one(
        {
            "_id": msg_id,
            "id": msg_id,
            "conversation_id": conv_id,
            "sender_id": my_id,
            "sender_name": me.get("name") or "AfterPhiver",
            "sender_emoji": me.get("avatar_emoji") or emoji,
            "message_type": "system",
            "text": welcome,
            "plan": None,
            "created_at": now_iso,
        }
    )

    # Send opt-in invites ONLY to verified mutual matches
    invited_ids = await _create_opt_in_group_invites(me, conv_doc, req.member_ids)
    hydrated = await _hydrate_conversation(conv_doc, me, tz_offset_minutes=tz_offset_minutes)
    hydrated["pending_invited_ids"] = invited_ids
    return hydrated


async def join_group(
    me: Dict[str, Any],
    group_id: str,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    if me.get("is_guest"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to join this squad.",
        )
    my_id = str(me["id"])
    async with _get_group_lock(group_id):
        conv = await conversations_collection.find_one({"id": group_id, "type": "group"})
        if not conv or conv.get("moderation_hidden") or my_id in (conv.get("reported_by_user_ids") or []):
            raise HTTPException(status_code=404, detail="Group squad not found.")

        blocked_ids = await _get_blocked_ids(my_id)
        if str(conv.get("creator_id") or "") in blocked_ids:
            raise HTTPException(status_code=403, detail="Cannot join this squad.")

        member_ids = [str(x) for x in (conv.get("member_ids") or [])]
        if my_id in member_ids:
            return await _hydrate_conversation(conv, me, tz_offset_minutes=tz_offset_minutes)

        if not conv.get("is_public"):
            raise HTTPException(status_code=403, detail="This group is private (invite-only).")

        max_m = int(conv.get("max_members") or 50)
        if max_m > 0 and len(member_ids) >= max_m:
            raise HTTPException(status_code=409, detail="This squad is currently full.")

        now_iso = datetime.now(timezone.utc).isoformat()
        join_text = f"{me.get('name') or 'New buddy'} joined the squad! 🙌"
        await conversations_collection.update_one(
            {"id": group_id},
            {
                "$addToSet": {"member_ids": my_id},
                "$set": {
                    "last_message_text": join_text,
                    "last_message_at": now_iso,
                    f"last_read_at_by_user.{my_id}": now_iso,
                    "updated_at": now_iso,
                },
            },
        )
        await group_invites_collection.update_many(
            {"group_id": group_id, "invitee_id": my_id, "status": "pending"},
            {"$set": {"status": "accepted", "responded_at": now_iso}},
        )

    msg_id = f"msg_{uuid.uuid4().hex[:20]}"
    msg_doc = {
        "_id": msg_id,
        "id": msg_id,
        "conversation_id": group_id,
        "sender_id": my_id,
        "sender_name": me.get("name") or "AfterPhiver",
        "sender_emoji": me.get("avatar_emoji") or "⚡",
        "message_type": "system",
        "text": join_text,
        "plan": None,
        "created_at": now_iso,
    }
    await messages_collection.insert_one(msg_doc)
    await ws_manager.broadcast(group_id, {"event": "message_created", "data": msg_doc})

    updated = await conversations_collection.find_one({"id": group_id})
    return await _hydrate_conversation(updated or conv, me, tz_offset_minutes=tz_offset_minutes)


async def add_members_to_group(
    me: Dict[str, Any],
    group_id: str,
    req: AddGroupMembersRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    my_id = str(me["id"])
    conv = await conversations_collection.find_one({"id": group_id, "type": "group"})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Group not found.")

    if my_id not in [str(x) for x in (conv.get("member_ids") or [])]:
        raise HTTPException(status_code=403, detail="Only group members can invite buddies.")

    invited_ids = await _create_opt_in_group_invites(me, conv, req.member_ids)
    if not invited_ids:
        raise HTTPException(
            status_code=400,
            detail="You can only invite mutual matches who aren't already in the squad.",
        )

    updated = await conversations_collection.find_one({"id": group_id})
    hydrated = await _hydrate_conversation(updated or conv, me, tz_offset_minutes=tz_offset_minutes)
    hydrated["pending_invited_ids"] = invited_ids
    hydrated["invited_count"] = len(invited_ids)
    return hydrated


async def list_my_group_invites(me: Dict[str, Any]) -> List[Dict[str, Any]]:
    my_id = str(me["id"])
    blocked_ids = await _get_blocked_ids(my_id)
    invites = (
        await group_invites_collection.find({"invitee_id": my_id, "status": "pending"})
        .sort("created_at", -1)
        .to_list(length=50)
    )
    out: List[Dict[str, Any]] = []
    for inv in invites:
        if str(inv.get("inviter_id") or "") in blocked_ids:
            continue
        grp = await conversations_collection.find_one({"id": inv.get("group_id")})
        if not grp or grp.get("moderation_hidden"):
            continue
        if my_id in [str(x) for x in (grp.get("member_ids") or [])]:
            continue
        clean = {k: v for k, v in inv.items() if k != "_id"}
        clean["member_count"] = len(grp.get("member_ids") or [])
        clean["max_members"] = int(grp.get("max_members") or 20)
        out.append(clean)
    return out


async def respond_to_group_invite(
    me: Dict[str, Any],
    invite_id: str,
    req: GroupInviteRespondRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    my_id = str(me["id"])
    inv = await group_invites_collection.find_one({"id": invite_id, "invitee_id": my_id})
    if not inv:
        raise HTTPException(status_code=404, detail="Group invite not found.")
    if inv.get("status") != "pending":
        raise HTTPException(status_code=409, detail="This group invite has already been used.")

    blocked_ids = await _get_blocked_ids(my_id)
    if str(inv.get("inviter_id") or "") in blocked_ids:
        raise HTTPException(status_code=403, detail="Group invite is no longer available.")

    now_iso = datetime.now(timezone.utc).isoformat()
    if not req.accept:
        await group_invites_collection.update_one(
            {"id": invite_id, "status": "pending"},
            {"$set": {"status": "declined", "responded_at": now_iso}},
        )
        return {"accepted": False, "invite_id": invite_id}

    group_id = str(inv["group_id"])
    join_text = f"🙌 {me.get('name') or 'Buddy'} accepted the squad invite!"
    async with _get_group_lock(group_id):
        conv = await conversations_collection.find_one({"id": group_id, "type": "group"})
        if not conv or conv.get("moderation_hidden"):
            raise HTTPException(status_code=404, detail="Group squad no longer exists.")
        if str(conv.get("creator_id") or "") in blocked_ids:
            raise HTTPException(status_code=403, detail="Group invite is no longer available.")

        member_ids = [str(x) for x in (conv.get("member_ids") or [])]
        max_m = int(conv.get("max_members") or 50)
        if my_id not in member_ids and max_m > 0 and len(member_ids) >= max_m:
            raise HTTPException(status_code=409, detail="This squad is currently full.")

        await conversations_collection.update_one(
            {"id": group_id},
            {
                "$addToSet": {"member_ids": my_id},
                "$set": {
                    "last_message_text": join_text,
                    "last_message_at": now_iso,
                    f"last_read_at_by_user.{my_id}": now_iso,
                    "updated_at": now_iso,
                },
            },
        )
        await group_invites_collection.update_one(
            {"id": invite_id},
            {"$set": {"status": "accepted", "responded_at": now_iso}},
        )

    msg_id = f"msg_{uuid.uuid4().hex[:20]}"
    msg_doc = {
        "_id": msg_id,
        "id": msg_id,
        "conversation_id": group_id,
        "sender_id": my_id,
        "sender_name": me.get("name") or "AfterPhiver",
        "sender_emoji": me.get("avatar_emoji") or "⚡",
        "message_type": "system",
        "text": join_text,
        "plan": None,
        "created_at": now_iso,
    }
    await messages_collection.insert_one(msg_doc)
    await ws_manager.broadcast(group_id, {"event": "message_created", "data": msg_doc})

    updated = await conversations_collection.find_one({"id": group_id})
    return {
        "accepted": True,
        "invite_id": invite_id,
        "conversation": await _hydrate_conversation(
            updated or conv,
            me,
            tz_offset_minutes=tz_offset_minutes,
        ),
    }


async def leave_group(me: Dict[str, Any], group_id: str) -> Dict[str, Any]:
    my_id = str(me["id"])
    conv = await conversations_collection.find_one({"id": group_id, "type": "group"})
    if not conv:
        raise HTTPException(status_code=404, detail="Group not found.")

    await conversations_collection.update_one(
        {"id": group_id},
        {"$pull": {"member_ids": my_id}},
    )
    return {"left": True, "group_id": group_id}


async def _verify_direct_partner_active_and_unblocked(
    my_id: str,
    conv: Dict[str, Any],
    blocked_ids: Optional[Set[str]] = None,
) -> None:
    if conv.get("type") != "direct":
        return
    b_ids = blocked_ids if blocked_ids is not None else await _get_blocked_ids(my_id)
    others = [str(x) for x in (conv.get("member_ids") or []) if str(x) != my_id]
    for oid in others:
        if oid in b_ids:
            raise HTTPException(status_code=403, detail="This conversation is unavailable.")
        partner_doc = await users_collection.find_one({"id": oid})
        if not partner_doc or partner_doc.get("moderation_hidden"):
            raise HTTPException(status_code=404, detail="Conversation unavailable.")


async def mark_conversation_read(me: Dict[str, Any], conversation_id: str) -> Dict[str, Any]:
    my_id = str(me["id"])
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members:
        raise HTTPException(status_code=403, detail="Not a member of this conversation.")
    await _verify_direct_partner_active_and_unblocked(my_id, conv)
    now_iso = datetime.now(timezone.utc).isoformat()
    await conversations_collection.update_one(
        {"id": conversation_id},
        {"$set": {f"last_read_at_by_user.{my_id}": now_iso}},
    )
    return {"read": True, "conversation_id": conversation_id, "read_at": now_iso}


async def get_conversation_detail(
    me: Dict[str, Any],
    conversation_id: str,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")
    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members and not conv.get("is_public"):
        raise HTTPException(status_code=403, detail="Not a member of this conversation.")
    await _verify_direct_partner_active_and_unblocked(my_id, conv)
    return await _hydrate_conversation(conv, me, tz_offset_minutes=tz_offset_minutes)


async def get_messages(
    me: Dict[str, Any],
    conversation_id: str,
    limit: int = 80,
    tz_offset_minutes: int = 0,
) -> List[Dict[str, Any]]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members and not conv.get("is_public"):
        raise HTTPException(status_code=403, detail="Not a participant in this chat.")

    blocked_ids = await _get_blocked_ids(my_id)
    await _verify_direct_partner_active_and_unblocked(my_id, conv, blocked_ids=blocked_ids)

    # Auto-update read cursor when a member opens the chat room
    if my_id in members:
        now_iso = datetime.now(timezone.utc).isoformat()
        await conversations_collection.update_one(
            {"id": conversation_id},
            {"$set": {f"last_read_at_by_user.{my_id}": now_iso}},
        )

    cap = max(1, min(limit, 200))
    msgs = (
        await messages_collection.find({"conversation_id": conversation_id})
        .sort("created_at", -1)
        .limit(cap)
        .to_list(length=cap)
    )
    msgs.reverse()

    quarantined_uids = await _get_quarantined_user_ids()
    excluded_uids = blocked_ids | quarantined_uids

    visible: List[Dict[str, Any]] = []
    for m in msgs:
        if m.get("moderation_hidden"):
            continue
        if str(m.get("sender_id") or "") in excluded_uids:
            continue
        if my_id in (m.get("reported_by_user_ids") or []):
            continue
        clean = {k: v for k, v in m.items() if k != "_id"}
        if clean.get("message_type") == "plan" and isinstance(clean.get("plan"), dict):
            clean["plan"] = _refresh_plan_dict(clean["plan"], tz_offset_minutes=tz_offset_minutes)
        visible.append(clean)
    return visible


async def send_message(
    me: Dict[str, Any],
    conversation_id: str,
    req: SendMessageRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    if me.get("is_guest"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to send messages and meetup plans.",
        )
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    blocked_ids = await _get_blocked_ids(my_id)
    await _verify_direct_partner_active_and_unblocked(my_id, conv, blocked_ids=blocked_ids)

    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members:
        if conv.get("type") == "group" and conv.get("is_public"):
            if str(conv.get("creator_id") or "") in blocked_ids:
                raise HTTPException(status_code=403, detail="Cannot join this squad.")
            async with _get_group_lock(conversation_id):
                fresh_conv = await conversations_collection.find_one({"id": conversation_id}) or conv
                fresh_members = [str(x) for x in (fresh_conv.get("member_ids") or [])]
                if my_id not in fresh_members:
                    max_m = int(fresh_conv.get("max_members") or 50)
                    if max_m > 0 and len(fresh_members) >= max_m:
                        raise HTTPException(status_code=409, detail="This squad is currently full.")
                    await conversations_collection.update_one(
                        {"id": conversation_id},
                        {"$addToSet": {"member_ids": my_id}},
                    )
                    fresh_members.append(my_id)
                members = fresh_members
        else:
            raise HTTPException(status_code=403, detail="Join this conversation before sending messages.")

    # Offline action queue idempotency: deterministic _id prevents race duplicates under concurrent retries
    client_msg_id = (req.client_message_id or "").strip()
    deterministic_msg_id: Optional[str] = None
    if client_msg_id:
        digest = hashlib.sha256(f"{conversation_id}:{my_id}:{client_msg_id}".encode("utf-8")).hexdigest()[:20]
        deterministic_msg_id = f"msg_idem_{digest}"
        existing_msg = await messages_collection.find_one({"_id": deterministic_msg_id})
        if existing_msg:
            clean_existing = {k: v for k, v in existing_msg.items() if k != "_id"}
            if clean_existing.get("message_type") == "plan" and isinstance(clean_existing.get("plan"), dict):
                clean_existing["plan"] = _refresh_plan_dict(clean_existing["plan"], tz_offset_minutes=tz_offset_minutes)
            return clean_existing

    text = (req.text or "").strip()
    plan_dict: Optional[Dict[str, Any]] = None

    if req.message_type == "plan":
        if not req.plan:
            raise HTTPException(status_code=400, detail="Plan details are required for plan messages.")
        effective_max_spots = (
            2
            if conv.get("type") == "direct"
            else (int(req.plan.max_spots) if req.plan.max_spots and req.plan.max_spots >= 2 else None)
        )
        hobby_norm = normalize_hobby_tag(req.plan.hobby) or req.plan.hobby.strip()
        starts_at_iso = ""
        if req.plan.starts_at:
            parsed_plan_dt = _parse_iso_utc(req.plan.starts_at)
            if parsed_plan_dt:
                starts_at_iso = parsed_plan_dt.isoformat()
        if not starts_at_iso:
            starts_at_iso = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()

        when_display = format_dynamic_schedule(
            starts_at_iso or None,
            fallback_text=(req.plan.when_text or "Tonight · 6:30 PM").strip(),
            tz_offset_minutes=tz_offset_minutes,
            include_venue=False,
        )
        short_code = uuid.uuid4().hex[:8]
        share_url = f"{get_public_share_base_url()}/plan/{short_code}"
        plan_dict = {
            "short_code": short_code,
            "share_url": share_url,
            "hobby": hobby_norm,
            "emoji": emoji_for_hobby(hobby_norm),
            "title": req.plan.title.strip(),
            "when_text": when_display,
            "starts_at": starts_at_iso,
            "creator_tz_offset_minutes": max(-720, min(840, int(tz_offset_minutes or 0))),
            "location_text": (req.plan.location_text or "TBD").strip(),
            "skill_tag": (req.plan.skill_tag or "").strip(),
            "max_spots": effective_max_spots,
            "rsvp_user_ids": [my_id],
            "waitlist_user_ids": [],
            "vouched_user_ids": [],
            "vouched_by_user_ids": [],
        }
        if not text:
            text = f"📅 Plan: {plan_dict['title']} ({plan_dict['when_text']})"
    elif not text:
        raise HTTPException(status_code=400, detail="Message text cannot be empty.")

    now_iso = datetime.now(timezone.utc).isoformat()
    msg_id = deterministic_msg_id or f"msg_{uuid.uuid4().hex[:20]}"
    sender_name = me.get("name") or "AfterPhiver"
    msg_doc: Dict[str, Any] = {
        "_id": msg_id,
        "id": msg_id,
        "conversation_id": conversation_id,
        "sender_id": my_id,
        "sender_name": sender_name,
        "sender_emoji": me.get("avatar_emoji") or "⚡",
        "message_type": req.message_type,
        "text": text,
        "plan": plan_dict,
        "created_at": now_iso,
    }
    if client_msg_id:
        msg_doc["client_message_id"] = client_msg_id

    if deterministic_msg_id:
        try:
            idem_res = await messages_collection.update_one(
                {"_id": deterministic_msg_id},
                {"$setOnInsert": msg_doc},
                upsert=True,
            )
            already_existed = idem_res.upserted_id is None
        except Exception as exc:
            if "E11000" in str(exc) or exc.__class__.__name__ == "DuplicateKeyError":
                already_existed = True
            else:
                raise
        if already_existed:
            existing_msg = await messages_collection.find_one({"_id": deterministic_msg_id}) or msg_doc
            clean_existing = {k: v for k, v in existing_msg.items() if k != "_id"}
            if clean_existing.get("message_type") == "plan" and isinstance(clean_existing.get("plan"), dict):
                clean_existing["plan"] = _refresh_plan_dict(clean_existing["plan"], tz_offset_minutes=tz_offset_minutes)
            return clean_existing
    else:
        await messages_collection.insert_one(msg_doc)

    update_fields: Dict[str, Any] = {
        "has_messages": True,
        "last_message_text": text,
        "last_message_at": now_iso,
        f"last_read_at_by_user.{my_id}": now_iso,
        "updated_at": now_iso,
    }
    if plan_dict and conv.get("type") == "group":
        update_fields["next_session_text"] = f"{plan_dict['when_text']} @ {plan_dict['location_text']}"
        if plan_dict.get("starts_at"):
            update_fields["starts_at"] = plan_dict["starts_at"]
        if plan_dict.get("location_text"):
            update_fields["venue_name"] = plan_dict["location_text"]

    await conversations_collection.update_one({"id": conversation_id}, {"$set": update_fields})

    clean_msg = {k: v for k, v in msg_doc.items() if k != "_id"}
    if clean_msg.get("message_type") == "plan" and isinstance(clean_msg.get("plan"), dict):
        clean_msg["plan"] = _refresh_plan_dict(clean_msg["plan"], tz_offset_minutes=tz_offset_minutes)
    await ws_manager.broadcast(conversation_id, {"event": "message_created", "data": clean_msg})

    if conv.get("type") == "direct":
        other_id = next((uid for uid in members if uid != my_id), None)
        if other_id and not other_id.startswith("demo_") and should_notify_direct_member(conv, other_id):
            notify_user(
                other_id,
                title=sender_name,
                body=text,
                data={"type": "direct_message", "conversation_id": conversation_id},
            )
    else:
        is_plan = req.message_type == "plan"
        grp_title = conv.get("title") or "Group Squad"
        for oid in members:
            if oid != my_id and not oid.startswith("demo_") and should_notify_group_member(
                conv, oid, is_plan_or_waitlist=is_plan
            ):
                notify_user(
                    oid,
                    title=f"📅 {grp_title}" if is_plan else grp_title,
                    body=f"{sender_name}: {text}",
                    data={
                        "type": "group_plan" if is_plan else "group_message",
                        "conversation_id": conversation_id,
                    },
                )

    if conv.get("type") == "direct" and not me.get("is_demo"):
        other_id = next((uid for uid in members if uid != my_id), None)
        if other_id and other_id.startswith("demo_"):
            asyncio.create_task(_simulate_demo_buddy_reply(conversation_id, other_id, conv))

    return clean_msg


async def _simulate_demo_buddy_reply(
    conversation_id: str,
    demo_user_id: str,
    conv: Dict[str, Any],
) -> None:
    try:
        demo_user = await users_collection.find_one({"id": demo_user_id})
        if not demo_user or not demo_user.get("is_demo"):
            return

        existing_demo_msgs = await messages_collection.count_documents(
            {"conversation_id": conversation_id, "sender_id": demo_user_id}
        )
        if existing_demo_msgs >= 3:
            return

        await asyncio.sleep(0.5)
        await ws_manager.broadcast(
            conversation_id,
            {
                "event": "typing",
                "data": {
                    "user_id": demo_user_id,
                    "user_name": demo_user.get("name") or "Buddy",
                },
            },
        )
        await asyncio.sleep(1.2)

        hobby = conv.get("hobby") or "a session"
        custom_welcome = (demo_user.get("welcome_reply") or "").strip()
        replies = [
            custom_welcome
            if custom_welcome
            else f"Hey! Awesome match — 6:30 PM works great for {hobby}!",
            f"Sounds great! 6:30 PM works really well for {hobby} — feel free to tap 'Plan' below to drop an invite card!",
            f"Awesome, let's lock it in! Do you have a favorite spot around {demo_user.get('city', 'town')}?",
            "Count me in! Looking forward to catching up after 5.",
        ]
        reply_text = replies[min(existing_demo_msgs, len(replies) - 1)]
        now_iso = datetime.now(timezone.utc).isoformat()
        msg_id = f"msg_{uuid.uuid4().hex[:20]}"
        reply_doc: Dict[str, Any] = {
            "_id": msg_id,
            "id": msg_id,
            "conversation_id": conversation_id,
            "sender_id": demo_user_id,
            "sender_name": demo_user.get("name") or "Buddy",
            "sender_emoji": demo_user.get("avatar_emoji") or "⚡",
            "message_type": "text",
            "text": reply_text,
            "plan": None,
            "created_at": now_iso,
        }
        await messages_collection.insert_one(reply_doc)
        await conversations_collection.update_one(
            {"id": conversation_id},
            {
                "$set": {
                    "has_messages": True,
                    "last_message_text": reply_text,
                    "last_message_at": now_iso,
                }
            },
        )
        clean_reply = {k: v for k, v in reply_doc.items() if k != "_id"}
        await ws_manager.broadcast(
            conversation_id,
            {"event": "message_created", "data": clean_reply},
        )
    except Exception:
        pass


async def toggle_plan_rsvp(
    me: Dict[str, Any],
    conversation_id: str,
    message_id: str,
    tz_offset_minutes: int = 0,
    desired_going: Optional[bool] = None,
) -> Dict[str, Any]:
    if me.get("is_guest"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Sign in with Google or Email to RSVP to meetup plans.",
        )
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    blocked_ids = await _get_blocked_ids(my_id)
    await _verify_direct_partner_active_and_unblocked(my_id, conv, blocked_ids=blocked_ids)

    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members:
        if conv.get("type") == "group" and conv.get("is_public"):
            if str(conv.get("creator_id") or "") in blocked_ids:
                raise HTTPException(status_code=403, detail="Cannot join this squad.")
            max_m = int(conv.get("max_members") or 50)
            if max_m > 0 and len(members) >= max_m:
                raise HTTPException(status_code=409, detail="This squad is currently full.")
            await conversations_collection.update_one(
                {"id": conversation_id},
                {"$addToSet": {"member_ids": my_id}},
            )
            members.append(my_id)
        else:
            raise HTTPException(status_code=403, detail="Join the chat to RSVP.")

    # Atomic court-cap critical section prevents 4-spot doubles from double-booking 5/4
    async with _get_plan_lock(message_id):
        msg = await messages_collection.find_one({"id": message_id, "conversation_id": conversation_id})
        if (
            not msg
            or msg.get("moderation_hidden")
            or msg.get("message_type") != "plan"
            or not isinstance(msg.get("plan"), dict)
        ):
            raise HTTPException(status_code=404, detail="Meetup plan card not found.")

        plan = dict(msg["plan"])
        rsvps: List[str] = [str(x) for x in (plan.get("rsvp_user_ids") or [])]
        waitlist: List[str] = [str(x) for x in (plan.get("waitlist_user_ids") or [])]
        raw_max = plan.get("max_spots")
        max_spots: Optional[int] = int(raw_max) if isinstance(raw_max, (int, float)) and int(raw_max) >= 2 else None

        promoted_user_id: Optional[str] = None

        if desired_going is True and (my_id in rsvps or my_id in waitlist):
            pass
        elif desired_going is False and (my_id not in rsvps and my_id not in waitlist):
            pass
        elif my_id in rsvps:
            rsvps = [x for x in rsvps if x != my_id]
            if max_spots and len(rsvps) < max_spots and waitlist:
                promoted_user_id = waitlist.pop(0)
                rsvps.append(promoted_user_id)
        elif my_id in waitlist:
            waitlist = [x for x in waitlist if x != my_id]
        else:
            if max_spots and len(rsvps) >= max_spots:
                waitlist.append(my_id)
            else:
                rsvps.append(my_id)

        plan["rsvp_user_ids"] = rsvps
        plan["waitlist_user_ids"] = waitlist
        plan["max_spots"] = max_spots

        await messages_collection.update_one({"id": message_id}, {"$set": {"plan": plan}})
        msg["plan"] = _refresh_plan_dict(plan, tz_offset_minutes=tz_offset_minutes)

    clean_msg = {k: v for k, v in msg.items() if k != "_id"}
    await ws_manager.broadcast(conversation_id, {"event": "message_updated", "data": clean_msg})

    if promoted_user_id:
        promoted_doc = await users_collection.find_one({"id": promoted_user_id})
        promoted_name = (promoted_doc or {}).get("name") or "A squad member"
        plan_title = plan.get("title") or "Meetup"
        now_iso = datetime.now(timezone.utc).isoformat()
        sys_id = f"msg_{uuid.uuid4().hex[:20]}"
        sys_text = f"🎉 {promoted_name} moved off the waitlist into '{plan_title}'!"
        sys_doc = {
            "_id": sys_id,
            "id": sys_id,
            "conversation_id": conversation_id,
            "sender_id": promoted_user_id,
            "sender_name": promoted_name,
            "sender_emoji": "🎉",
            "message_type": "system",
            "text": sys_text,
            "plan": None,
            "created_at": now_iso,
        }
        await messages_collection.insert_one(sys_doc)
        clean_sys = {k: v for k, v in sys_doc.items() if k != "_id"}
        await ws_manager.broadcast(conversation_id, {"event": "message_created", "data": clean_sys})

        if should_notify_group_member(conv, promoted_user_id, is_plan_or_waitlist=True):
            notify_user(
                promoted_user_id,
                title="🎉 Spot Opened — You're In!",
                body=f"You moved off the waitlist into '{plan_title}' ({plan.get('when_text') or 'upcoming'}).",
                data={"type": "waitlist_promoted", "conversation_id": conversation_id},
            )

    return clean_msg


async def vouch_plan_attendance(
    me: Dict[str, Any],
    conversation_id: str,
    message_id: str,
    req: VouchPlanRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    """
    Anti-Flake Post-Game 'GG' Show-Up Vouch:
    Confirmed participants award +1 Show-Up Streak to players who showed up IRL.
    Idempotent per (message_id, attendee_id) so one meetup never inflates a user's count twice.
    """
    if me.get("is_guest"):
        raise HTTPException(status_code=403, detail="Sign in to award Show-Up vouches.")

    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    async with _get_plan_lock(message_id):
        msg = await messages_collection.find_one({"id": message_id, "conversation_id": conversation_id})
        if (
            not msg
            or msg.get("moderation_hidden")
            or msg.get("message_type") != "plan"
            or not isinstance(msg.get("plan"), dict)
        ):
            raise HTTPException(status_code=404, detail="Meetup plan not found.")

        plan = dict(msg["plan"])
        starts_dt = _parse_iso_utc(plan.get("starts_at"))
        now_utc = datetime.now(timezone.utc)
        if starts_dt is None or now_utc < starts_dt + timedelta(minutes=30):
            raise HTTPException(
                status_code=400,
                detail="Show-Up vouches open 30 minutes after the meetup starts.",
            )

        rsvp_set = {str(x) for x in (plan.get("rsvp_user_ids") or [])}
        if my_id not in rsvp_set:
            raise HTTPException(status_code=403, detail="Only confirmed meetup participants can vouch attendance.")
        if len(rsvp_set) < 2:
            raise HTTPException(
                status_code=400,
                detail="At least 2 confirmed participants are required to vouch a meetup.",
            )

        valid_attendees = [
            uid.strip()
            for uid in req.attended_user_ids
            if uid and uid.strip() in rsvp_set and uid.strip() != my_id
        ]
        if not valid_attendees:
            raise HTTPException(
                status_code=400,
                detail="Select at least one other confirmed participant who showed up.",
            )

        now_iso = now_utc.isoformat()
        vouched_ids = set(str(x) for x in (plan.get("vouched_user_ids") or []))
        vouched_by = set(str(x) for x in (plan.get("vouched_by_user_ids") or []))
        vouched_by.add(my_id)

        awarded_count = 0
        for attendee_id in set(valid_attendees):
            vouch_key = f"vouch_{message_id}_{attendee_id}"
            vouch_res = await vouch_events_collection.update_one(
                {"_id": vouch_key},
                {
                    "$setOnInsert": {
                        "_id": vouch_key,
                        "id": vouch_key,
                        "message_id": message_id,
                        "conversation_id": conversation_id,
                        "attendee_id": attendee_id,
                        "vouched_by": my_id,
                        "created_at": now_iso,
                    }
                },
                upsert=True,
            )
            if vouch_res.upserted_id is not None:
                await users_collection.update_one(
                    {"id": attendee_id},
                    {"$inc": {"verified_meetups_count": 1, "show_up_count": 1}},
                )
                awarded_count += 1
            vouched_ids.add(attendee_id)

        plan["vouched_user_ids"] = sorted(vouched_ids)
        plan["vouched_by_user_ids"] = sorted(vouched_by)
        await messages_collection.update_one({"id": message_id}, {"$set": {"plan": plan}})
        msg["plan"] = _refresh_plan_dict(plan, tz_offset_minutes=tz_offset_minutes)
    clean_msg = {k: v for k, v in msg.items() if k != "_id"}
    await ws_manager.broadcast(conversation_id, {"event": "message_updated", "data": clean_msg})
    return {
        "vouched": True,
        "awarded_count": awarded_count,
        "message": clean_msg,
    }


async def get_tonight_beacons(
    me: Dict[str, Any],
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    """
    Powers the 'Happening Tonight (5–10 PM)' horizontal live beacon rail on Discover & Squads
    plus nearby players with active 'Free Tonight?' flares.
    """
    my_id = str(me["id"])
    my_city = (me.get("city") or "").strip()
    my_hobbies_lower = {str(h).lower() for h in (me.get("hobbies") or [])}
    blocked_ids = await _get_blocked_ids(my_id)
    now_utc = datetime.now(timezone.utc)

    # Ensure demo community is seeded/fresh if enabled
    public_groups = await conversations_collection.find({"type": "group", "is_public": True}).to_list(length=80)
    if not public_groups:
        await seed_starter_community_if_enabled()
        public_groups = await conversations_collection.find({"type": "group", "is_public": True}).to_list(length=80)

    hidden_users_docs = await users_collection.find({"moderation_hidden": True}).to_list(length=500)
    quarantined_user_ids = {str(u.get("id") or u.get("_id") or "") for u in hidden_users_docs}
    excluded_user_ids = blocked_ids | quarantined_user_ids

    groups_by_id = {
        str(g["id"]): g
        for g in public_groups
        if not g.get("moderation_hidden")
        and my_id not in (g.get("reported_by_user_ids") or [])
        and str(g.get("creator_id") or "") not in excluded_user_ids
    }

    plan_msgs = (
        await messages_collection.find(
            {
                "conversation_id": {"$in": list(groups_by_id.keys())},
                "message_type": "plan",
            }
        )
        .sort("created_at", -1)
        .to_list(length=120)
    )

    beacons: List[Dict[str, Any]] = []
    seen_groups: Set[str] = set()
    for m in plan_msgs:
        if (
            m.get("moderation_hidden")
            or my_id in (m.get("reported_by_user_ids") or [])
            or str(m.get("sender_id") or "") in excluded_user_ids
        ):
            continue
        cid = str(m.get("conversation_id") or "")
        if cid in seen_groups or cid not in groups_by_id:
            continue
        grp = groups_by_id[cid]
        raw_plan = m.get("plan")
        if not isinstance(raw_plan, dict):
            continue

        plan = _refresh_plan_dict(raw_plan, tz_offset_minutes=tz_offset_minutes)
        starts_dt = _parse_iso_utc(plan.get("starts_at"))
        minutes_until = 90
        if starts_dt is not None:
            minutes_until = int(round((starts_dt - now_utc).total_seconds() / 60.0))
            # Show plans starting within [-45 mins .. +16 hours]
            if minutes_until < -45 or minutes_until > 960:
                continue

        rsvp_ids = [str(x) for x in (plan.get("rsvp_user_ids") or [])]
        raw_max = plan.get("max_spots")
        max_spots = int(raw_max) if isinstance(raw_max, (int, float)) and int(raw_max) >= 2 else int(grp.get("max_members") or 12)
        spots_left = max(0, max_spots - len(rsvp_ids))
        is_rsvped = my_id in rsvp_ids
        if spots_left <= 0 and not is_rsvped:
            continue

        city_str = str(grp.get("city") or "Nearby")
        city_tier, dist_km, dist_label = compute_city_proximity(my_city, city_str)
        hobby_str = str(plan.get("hobby") or grp.get("hobby") or "Hangout")

        seen_groups.add(cid)
        beacons.append(
            {
                "short_code": str(plan.get("short_code") or ""),
                "share_url": str(plan.get("share_url") or ""),
                "conversation_id": cid,
                "message_id": str(m["id"]),
                "group_title": str(grp.get("title") or "Squad"),
                "hobby": hobby_str,
                "emoji": str(plan.get("emoji") or grp.get("emoji") or emoji_for_hobby(hobby_str)),
                "title": str(plan.get("title") or grp.get("title") or "Evening Session"),
                "when_text": str(plan.get("when_text") or "Tonight"),
                "starts_at": str(plan.get("starts_at") or ""),
                "minutes_until_start": minutes_until,
                "venue_name": str(plan.get("location_text") or grp.get("venue_name") or city_str),
                "skill_tag": str(plan.get("skill_tag") or ""),
                "city": city_str,
                "city_tier": city_tier,
                "distance_km": dist_km,
                "distance_label": dist_label,
                "rsvp_count": len(rsvp_ids),
                "max_spots": max_spots,
                "spots_left": spots_left,
                "is_rsvped": is_rsvped,
                "matches_my_hobby": hobby_str.lower() in my_hobbies_lower,
                "organizer_name": str(m.get("sender_name") or "Organizer").split(" ")[0],
            }
        )

    beacons.sort(
        key=lambda b: (
            int(b["city_tier"]) == 0,
            int(b["city_tier"]) == 1,
            -int(float(b["distance_km"]) // 50),
            bool(b["matches_my_hobby"]),
            -max(0, int(b["minutes_until_start"])),
        ),
        reverse=True,
    )

    # Also collect nearby non-guest players with live 'Free Tonight?' flares
    all_users = await users_collection.find(
        {"is_guest": {"$ne": True}, "moderation_hidden": {"$ne": True}}
    ).to_list(length=400)
    free_players: List[Dict[str, Any]] = []
    for u in all_users:
        if u.get("moderation_hidden") or u.get("is_guest"):
            continue
        uid = str(u.get("id") or u.get("_id") or "")
        if not uid or uid == my_id or uid in excluded_user_ids:
            continue
        until_dt = _parse_iso_utc(u.get("free_tonight_until"))
        if not until_dt or until_dt <= now_utc:
            continue
        card = serialize_user(u, include_private=False)
        card.update(compute_compatibility(me, u))
        free_players.append(card)

    free_players.sort(
        key=lambda c: (
            int(c.get("city_tier", 2)) == 0,
            int(c.get("city_tier", 2)) == 1,
            len(c.get("shared_hobbies") or []) > 0,
            int(c.get("match_score") or 0),
        ),
        reverse=True,
    )

    return {
        "beacons": beacons[:12],
        "free_players": free_players[:12],
    }


async def get_plan_by_short_code(
    short_code: str,
    tz_offset_minutes: int = 0,
    base_url_override: Optional[str] = None,
) -> Dict[str, Any]:
    code = (short_code or "").strip()
    if not code:
        raise HTTPException(status_code=404, detail="Game Pass not found.")

    msg = await messages_collection.find_one({"plan.short_code": code})
    if not msg or msg.get("moderation_hidden") or not isinstance(msg.get("plan"), dict):
        await seed_starter_community_if_enabled()
        msg = await messages_collection.find_one({"plan.short_code": code})
    if not msg or msg.get("moderation_hidden") or not isinstance(msg.get("plan"), dict):
        raise HTTPException(status_code=404, detail="Game Pass not found.")

    conv = await conversations_collection.find_one({"id": msg.get("conversation_id")})
    if not conv or conv.get("moderation_hidden") or not conv.get("is_public"):
        raise HTTPException(status_code=404, detail="Game Pass not found.")

    sender_id = str(msg.get("sender_id") or "")
    if sender_id:
        sender_doc = await users_collection.find_one({"id": sender_id})
        if sender_doc and sender_doc.get("moderation_hidden"):
            raise HTTPException(status_code=404, detail="Game Pass not found.")

    effective_tz = tz_offset_minutes
    if effective_tz == 0 and msg["plan"].get("creator_tz_offset_minutes") is not None:
        effective_tz = int(msg["plan"].get("creator_tz_offset_minutes") or 0)

    plan = _refresh_plan_dict(msg["plan"], tz_offset_minutes=effective_tz)
    rsvp_ids = [str(x) for x in (plan.get("rsvp_user_ids") or [])]
    raw_max = plan.get("max_spots")
    max_spots = int(raw_max) if isinstance(raw_max, (int, float)) and int(raw_max) >= 2 else None
    spots_left = max(0, max_spots - len(rsvp_ids)) if max_spots else None
    share_base = (base_url_override or get_public_share_base_url()).rstrip("/")

    return {
        "short_code": code,
        "share_url": f"{share_base}/plan/{code}",
        "deep_link": f"afterphive://plan/{code}",
        "conversation_id": str(conv["id"]),
        "message_id": str(msg["id"]),
        "is_public": bool(conv.get("is_public", False)),
        "group_title": str(conv.get("title") or "AfterPhive Meetup"),
        "city": str(conv.get("city") or "Nearby"),
        "organizer_name": str(msg.get("sender_name") or "AfterPhive Player").split(" ")[0],
        "hobby": str(plan.get("hobby") or conv.get("hobby") or "Sport"),
        "emoji": str(plan.get("emoji") or conv.get("emoji") or "⚡"),
        "title": str(plan.get("title") or "Evening Session"),
        "when_text": str(plan.get("when_text") or "Tonight"),
        "starts_at": str(plan.get("starts_at") or ""),
        "venue_name": str(plan.get("location_text") or "TBD"),
        "rsvp_count": len(rsvp_ids),
        "max_spots": max_spots,
        "spots_left": spots_left,
    }


async def rsvp_plan_by_short_code(
    me: Dict[str, Any],
    short_code: str,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    info = await get_plan_by_short_code(short_code, tz_offset_minutes=tz_offset_minutes)
    updated_msg = await toggle_plan_rsvp(
        me,
        info["conversation_id"],
        info["message_id"],
        tz_offset_minutes=tz_offset_minutes,
        desired_going=True,
    )
    conv = await conversations_collection.find_one({"id": info["conversation_id"]})
    return {
        "message": updated_msg,
        "conversation": await _hydrate_conversation(conv, me, tz_offset_minutes=tz_offset_minutes)
        if conv
        else None,
    }


def render_game_pass_html(pass_data: Dict[str, Any]) -> str:
    """
    Renders a rich OpenGraph + mobile-styled 'Fill the Court' Game Pass card at GET /plan/{short_code}
    for WhatsApp, Instagram Story, iMessage & Telegram link previews.
    """
    raw_emoji = str(pass_data.get("emoji") or "🏸")
    raw_hobby = str(pass_data.get("hobby") or "Sports")
    raw_title = str(pass_data.get("title") or "After-5 Session")
    raw_group_title = str(pass_data.get("group_title") or "AfterPhive Squad")
    raw_when_text = str(pass_data.get("when_text") or "Tonight")
    raw_venue = str(pass_data.get("venue_name") or "Local Venue")
    raw_city = str(pass_data.get("city") or "")
    raw_organizer = str(pass_data.get("organizer_name") or "Buddy")
    raw_share_url = str(pass_data.get("share_url") or "")
    raw_deep_link = str(pass_data.get("deep_link") or "afterphive://open")

    emoji = html.escape(raw_emoji, quote=True)
    hobby = html.escape(raw_hobby, quote=True)
    title = html.escape(raw_title, quote=True)
    group_title = html.escape(raw_group_title, quote=True)
    when_text = html.escape(raw_when_text, quote=True)
    venue = html.escape(raw_venue, quote=True)
    city = html.escape(raw_city, quote=True)
    organizer = html.escape(raw_organizer, quote=True)
    share_url = html.escape(raw_share_url, quote=True)
    deep_link = html.escape(raw_deep_link, quote=True)

    rsvp_count = int(pass_data.get("rsvp_count") or 1)
    max_spots = pass_data.get("max_spots")
    spots_left = pass_data.get("spots_left")
    if max_spots:
        if spots_left and spots_left > 0:
            spot_Word = "Spot" if spots_left == 1 else "Spots"
            spots_badge = f"{rsvp_count}/{max_spots} Filled — {spots_left} {spot_Word} Left!"
        else:
            spots_badge = f"{rsvp_count}/{max_spots} Filled — Waitlist Open"
    else:
        spots_badge = f"{rsvp_count} Going — Open Drop-In"
    spots_badge_esc = html.escape(spots_badge, quote=True)

    og_title_esc = html.escape(f"{raw_emoji} {raw_title} · {spots_badge}", quote=True)
    og_desc_esc = html.escape(
        f"{raw_when_text} @ {raw_venue} ({raw_city}) · Hosted by {raw_organizer} on AfterPhive — 100% free after-5 sports & hobbies.",
        quote=True,
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{og_title_esc}</title>
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="AfterPhive" />
  <meta property="og:title" content="{og_title_esc}" />
  <meta property="og:description" content="{og_desc_esc}" />
  <meta property="og:url" content="{share_url}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{og_title_esc}" />
  <meta name="twitter:description" content="{og_desc_esc}" />
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
      background: #0F1115; color: #FAF9F6; min-height: 100vh;
      display: flex; align-items: center; justify-content: center; padding: 20px;
    }}
    .pass {{
      width: 100%; max-width: 420px; background: #181B22;
      border: 1px solid rgba(242,84,45,0.35); border-radius: 24px;
      padding: 28px 24px; box-shadow: 0 24px 60px rgba(0,0,0,0.45);
    }}
    .brand {{
      display: flex; align-items: center; justify-content: space-between;
      font-size: 13px; font-weight: 800; letter-spacing: 0.04em;
      color: #F2542D; text-transform: uppercase; margin-bottom: 18px;
    }}
    .live-pill {{
      background: rgba(22,163,74,0.16); color: #4ADE80;
      padding: 5px 11px; border-radius: 999px; font-size: 12px; font-weight: 700;
    }}
    .sport {{ font-size: 40px; margin-bottom: 10px; }}
    h1 {{ font-size: 24px; line-height: 1.22; margin-bottom: 8px; color: #FFFFFF; }}
    .sub {{ color: #9CA3AF; font-size: 14px; margin-bottom: 20px; }}
    .meta {{
      background: #0F1115; border-radius: 16px; padding: 16px;
      display: grid; gap: 12px; margin-bottom: 22px; border: 1px solid #262A34;
    }}
    .row {{ display: flex; align-items: flex-start; gap: 10px; font-size: 14px; color: #E5E7EB; font-weight: 600; }}
    .spots {{
      background: rgba(242,84,45,0.14); border: 1px solid rgba(242,84,45,0.4);
      color: #FF8A6B; padding: 12px 14px; border-radius: 14px;
      font-weight: 800; font-size: 14px; text-align: center; margin-bottom: 20px;
    }}
    .cta {{
      display: block; width: 100%; text-align: center; text-decoration: none;
      background: #F2542D; color: #FFFFFF; font-weight: 800; font-size: 16px;
      padding: 15px 18px; border-radius: 14px;
    }}
    .foot {{ margin-top: 14px; text-align: center; font-size: 12px; color: #6B7280; }}
  </style>
</head>
<body>
  <main class="pass">
    <div class="brand">
      <span>AfterPhive Game Pass</span>
      <span class="live-pill">{hobby}</span>
    </div>
    <div class="sport">{emoji}</div>
    <h1>{title}</h1>
    <p class="sub">{group_title} · Hosted by {organizer}</p>
    <div class="meta">
      <div class="row"><span>🗓️</span><span>{when_text}</span></div>
      <div class="row"><span>📍</span><span>{venue} ({city})</span></div>
    </div>
    <div class="spots">{spots_badge_esc}</div>
    <a class="cta" href="{deep_link}">Claim Spot in AfterPhive</a>
    <p class="foot">Meet people who do what you love after 5 · 100% Free</p>
  </main>
</body>
</html>"""


async def set_conversation_notification_mode(
    me: Dict[str, Any],
    conversation_id: str,
    req: SetNotificationModeRequest,
    tz_offset_minutes: int = 0,
) -> Dict[str, Any]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members:
        raise HTTPException(status_code=403, detail="Not a member of this conversation.")
    await _verify_direct_partner_active_and_unblocked(my_id, conv)

    if req.mode == "muted":
        await conversations_collection.update_one(
            {"id": conversation_id},
            {
                "$addToSet": {"muted_user_ids": my_id},
                "$pull": {"all_alerts_user_ids": my_id},
            },
        )
    elif req.mode == "all":
        await conversations_collection.update_one(
            {"id": conversation_id},
            {
                "$pull": {"muted_user_ids": my_id},
                "$addToSet": {"all_alerts_user_ids": my_id},
            },
        )
    else:
        await conversations_collection.update_one(
            {"id": conversation_id},
            {"$pull": {"muted_user_ids": my_id, "all_alerts_user_ids": my_id}},
        )

    updated = await conversations_collection.find_one({"id": conversation_id})
    return await _hydrate_conversation(updated or conv, me, tz_offset_minutes=tz_offset_minutes)
