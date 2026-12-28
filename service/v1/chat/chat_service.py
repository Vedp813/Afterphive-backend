import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, Field

from config.db.mongo_db import (
    blocks_collection,
    conversations_collection,
    messages_collection,
    users_collection,
)
from service.v1.hobbies.catalog import emoji_for_hobby, serialize_user
from service.v1.realtime.ws_manager import ws_manager


class CreateGroupRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=80)
    hobby: str = Field(..., min_length=1, max_length=50)
    city: Optional[str] = Field(default="Nearby", max_length=80)
    description: Optional[str] = Field(default="", max_length=300)
    next_session_text: Optional[str] = Field(default="", max_length=100)
    is_public: bool = Field(default=True)
    max_members: int = Field(default=20, ge=2, le=200)
    member_ids: List[str] = Field(default_factory=list)


class AddGroupMembersRequest(BaseModel):
    member_ids: List[str] = Field(..., min_length=1)


class PlanPayload(BaseModel):
    hobby: str = Field(..., min_length=1, max_length=50)
    title: str = Field(..., min_length=2, max_length=100)
    when_text: str = Field(..., min_length=2, max_length=80)
    location_text: str = Field(default="TBD", max_length=120)


class SendMessageRequest(BaseModel):
    text: Optional[str] = Field(default="", max_length=2000)
    message_type: str = Field(default="text", pattern="^(text|plan)$")
    plan: Optional[PlanPayload] = None


class StartDirectChatRequest(BaseModel):
    target_user_id: str


async def _hydrate_conversation(conv: Dict[str, Any], viewer: Dict[str, Any]) -> Dict[str, Any]:
    viewer_id = str(viewer["id"])
    member_ids = [str(uid) for uid in (conv.get("member_ids") or [])]

    members_docs = await users_collection.find({"id": {"$in": member_ids[:12]}}).to_list(length=12)
    members_map = {str(u["id"]): serialize_user(u) for u in members_docs}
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

    return {
        "id": str(conv["id"]),
        "type": conv_type,
        "is_public": bool(conv.get("is_public", False)),
        "title": title or "Hobby Chat",
        "hobby": group_hobby,
        "shared_hobbies": conv.get("shared_hobbies") or ([group_hobby] if group_hobby else []),
        "emoji": emoji,
        "city": conv.get("city") or "Nearby",
        "description": conv.get("description") or "",
        "next_session_text": conv.get("next_session_text") or "",
        "max_members": int(conv.get("max_members") or 20),
        "member_count": len(member_ids),
        "member_ids": member_ids,
        "is_member": viewer_id in member_ids,
        "matches_my_hobby": matches_my_hobby,
        "creator_id": str(conv.get("creator_id") or ""),
        "partner": partner,
        "members_preview": member_previews[:6],
        "last_message_text": conv.get("last_message_text") or "",
        "last_message_at": conv.get("last_message_at") or conv.get("created_at") or "",
        "created_at": conv.get("created_at") or "",
    }


async def list_my_conversations(
    me: Dict[str, Any],
    kind: Optional[str] = None,
) -> List[Dict[str, Any]]:
    my_id = str(me["id"])
    blocked_docs = await blocks_collection.find({"blocker_id": my_id}).to_list(length=500)
    blocked_ids = {str(b.get("blocked_id")) for b in blocked_docs}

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
        if c.get("type") == "direct":
            others = [str(uid) for uid in (c.get("member_ids") or []) if str(uid) != my_id]
            if any(o in blocked_ids for o in others):
                continue
        out.append(await _hydrate_conversation(c, me))
    return out


async def start_or_get_direct_chat(me: Dict[str, Any], target_user_id: str) -> Dict[str, Any]:
    my_id = str(me["id"])
    target_id = target_user_id.strip()
    if not target_id or target_id == my_id:
        raise HTTPException(status_code=400, detail="Invalid target user.")

    target = await users_collection.find_one({"id": target_id})
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")

    my_lower = {h.lower(): h for h in (me.get("hobbies") or [])}
    shared = [h for h in (target.get("hobbies") or []) if h.lower() in my_lower]

    pair_key = ":".join(sorted([my_id, target_id]))
    existing = await conversations_collection.find_one({"type": "direct", "pair_key": pair_key})
    if existing:
        return await _hydrate_conversation(existing, me)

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
        "last_message_text": "Chat started! Plan a session 👋",
        "last_message_at": now_iso,
        "created_at": now_iso,
        "updated_at": now_iso,
    }
    await conversations_collection.insert_one(doc)
    return await _hydrate_conversation(doc, me)


async def list_public_groups(
    me: Dict[str, Any],
    hobby_filter: Optional[str] = None,
    search_query: Optional[str] = None,
) -> List[Dict[str, Any]]:
    convs = (
        await conversations_collection.find({"type": "group", "is_public": True})
        .sort("last_message_at", -1)
        .to_list(length=100)
    )

    hobby_q = (hobby_filter or "").strip().lower()
    q = (search_query or "").strip().lower()

    hydrated: List[Dict[str, Any]] = []
    for c in convs:
        if hobby_q and hobby_q != "all":
            if hobby_q not in (c.get("hobby") or "").lower():
                continue
        if q:
            haystack = " ".join(
                [
                    str(c.get("title") or ""),
                    str(c.get("hobby") or ""),
                    str(c.get("city") or ""),
                    str(c.get("description") or ""),
                ]
            ).lower()
            if q not in haystack:
                continue
        hydrated.append(await _hydrate_conversation(c, me))

    # Rank squads that match the user's hobbies first!
    hydrated.sort(
        key=lambda g: (bool(g.get("matches_my_hobby")), g.get("last_message_at") or ""),
        reverse=True,
    )
    return hydrated


async def create_group_conversation(me: Dict[str, Any], req: CreateGroupRequest) -> Dict[str, Any]:
    my_id = str(me["id"])
    now_iso = datetime.now(timezone.utc).isoformat()
    conv_id = f"grp_{uuid.uuid4().hex[:20]}"

    unique_members: List[str] = [my_id]
    for uid in req.member_ids:
        u_clean = (uid or "").strip()
        if u_clean and u_clean not in unique_members:
            user_exists = await users_collection.find_one({"id": u_clean})
            if user_exists:
                unique_members.append(u_clean)

    hobby_clean = req.hobby.strip()
    emoji = emoji_for_hobby(hobby_clean)
    welcome = f"{me.get('name', 'Someone')} created '{req.title.strip()}' for {hobby_clean}!"

    conv_doc = {
        "_id": conv_id,
        "id": conv_id,
        "type": "group",
        "is_public": req.is_public,
        "title": req.title.strip(),
        "hobby": hobby_clean,
        "emoji": emoji,
        "city": (req.city or me.get("city") or "Nearby").strip(),
        "description": (req.description or "").strip(),
        "next_session_text": (req.next_session_text or "").strip(),
        "max_members": req.max_members,
        "creator_id": my_id,
        "member_ids": unique_members,
        "last_message_text": welcome,
        "last_message_at": now_iso,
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
    return await _hydrate_conversation(conv_doc, me)


async def join_group(me: Dict[str, Any], group_id: str) -> Dict[str, Any]:
    my_id = str(me["id"])
    conv = await conversations_collection.find_one({"id": group_id, "type": "group"})
    if not conv:
        raise HTTPException(status_code=404, detail="Group squad not found.")

    member_ids = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id in member_ids:
        return await _hydrate_conversation(conv, me)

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
                "updated_at": now_iso,
            },
        },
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
    return await _hydrate_conversation(updated or conv, me)


async def add_members_to_group(
    me: Dict[str, Any],
    group_id: str,
    req: AddGroupMembersRequest,
) -> Dict[str, Any]:
    my_id = str(me["id"])
    conv = await conversations_collection.find_one({"id": group_id, "type": "group"})
    if not conv:
        raise HTTPException(status_code=404, detail="Group not found.")

    if my_id not in [str(x) for x in (conv.get("member_ids") or [])]:
        raise HTTPException(status_code=403, detail="Only group members can invite buddies.")

    valid_to_add: List[str] = []
    for uid in req.member_ids:
        u = await users_collection.find_one({"id": uid.strip()})
        if u:
            valid_to_add.append(str(u["id"]))

    if valid_to_add:
        await conversations_collection.update_one(
            {"id": group_id},
            {"$addToSet": {"member_ids": {"$each": valid_to_add}}},
        )

    updated = await conversations_collection.find_one({"id": group_id})
    return await _hydrate_conversation(updated or conv, me)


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


async def get_conversation_detail(me: Dict[str, Any], conversation_id: str) -> Dict[str, Any]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members and not conv.get("is_public"):
        raise HTTPException(status_code=403, detail="Not a member of this conversation.")
    return await _hydrate_conversation(conv, me)


async def get_messages(
    me: Dict[str, Any],
    conversation_id: str,
    limit: int = 80,
) -> List[Dict[str, Any]]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members and not conv.get("is_public"):
        raise HTTPException(status_code=403, detail="Not a participant in this chat.")

    msgs = (
        await messages_collection.find({"conversation_id": conversation_id})
        .sort("created_at", 1)
        .to_list(length=max(1, min(limit, 200)))
    )
    for m in msgs:
        m.pop("_id", None)
    return msgs


async def send_message(
    me: Dict[str, Any],
    conversation_id: str,
    req: SendMessageRequest,
) -> Dict[str, Any]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members:
        if conv.get("type") == "group" and conv.get("is_public"):
            # Auto-join public squad when posting!
            await conversations_collection.update_one(
                {"id": conversation_id},
                {"$addToSet": {"member_ids": my_id}},
            )
        else:
            raise HTTPException(status_code=403, detail="Join this conversation before sending messages.")

    text = (req.text or "").strip()
    plan_dict: Optional[Dict[str, Any]] = None

    if req.message_type == "plan":
        if not req.plan:
            raise HTTPException(status_code=400, detail="Plan details are required for plan messages.")
        plan_dict = {
            "hobby": req.plan.hobby.strip(),
            "emoji": emoji_for_hobby(req.plan.hobby),
            "title": req.plan.title.strip(),
            "when_text": req.plan.when_text.strip(),
            "location_text": (req.plan.location_text or "TBD").strip(),
            "rsvp_user_ids": [my_id],
        }
        if not text:
            text = f"📅 Plan: {plan_dict['title']} ({plan_dict['when_text']})"
    elif not text:
        raise HTTPException(status_code=400, detail="Message text cannot be empty.")

    now_iso = datetime.now(timezone.utc).isoformat()
    msg_id = f"msg_{uuid.uuid4().hex[:20]}"
    msg_doc: Dict[str, Any] = {
        "_id": msg_id,
        "id": msg_id,
        "conversation_id": conversation_id,
        "sender_id": my_id,
        "sender_name": me.get("name") or "AfterPhiver",
        "sender_emoji": me.get("avatar_emoji") or "⚡",
        "message_type": req.message_type,
        "text": text,
        "plan": plan_dict,
        "created_at": now_iso,
    }
    await messages_collection.insert_one(msg_doc)

    update_fields: Dict[str, Any] = {
        "last_message_text": text,
        "last_message_at": now_iso,
        "updated_at": now_iso,
    }
    if plan_dict and conv.get("type") == "group":
        update_fields["next_session_text"] = f"{plan_dict['when_text']} @ {plan_dict['location_text']}"

    await conversations_collection.update_one({"id": conversation_id}, {"$set": update_fields})

    clean_msg = {k: v for k, v in msg_doc.items() if k != "_id"}
    await ws_manager.broadcast(conversation_id, {"event": "message_created", "data": clean_msg})

    # If 1-on-1 chatting with a starter demo buddy, simulate a realistic live reply!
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
        replies = [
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
            {"$set": {"last_message_text": reply_text, "last_message_at": now_iso}},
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
) -> Dict[str, Any]:
    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found.")

    my_id = str(me["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if my_id not in members:
        raise HTTPException(status_code=403, detail="Join the chat to RSVP.")

    msg = await messages_collection.find_one({"id": message_id, "conversation_id": conversation_id})
    if not msg or msg.get("message_type") != "plan" or not isinstance(msg.get("plan"), dict):
        raise HTTPException(status_code=404, detail="Meetup plan card not found.")

    plan = dict(msg["plan"])
    rsvps: List[str] = [str(x) for x in (plan.get("rsvp_user_ids") or [])]
    if my_id in rsvps:
        rsvps = [x for x in rsvps if x != my_id]
    else:
        rsvps.append(my_id)
    plan["rsvp_user_ids"] = rsvps

    await messages_collection.update_one({"id": message_id}, {"$set": {"plan": plan}})
    msg["plan"] = plan
    clean_msg = {k: v for k, v in msg.items() if k != "_id"}
    await ws_manager.broadcast(conversation_id, {"event": "message_updated", "data": clean_msg})
    return clean_msg
