import os
from datetime import datetime, timezone
from typing import Any, Dict, List

from config.db.mongo_db import (
    conversations_collection,
    messages_collection,
    swipes_collection,
    users_collection,
)
from config.log.logger import logger

STARTER_PROFILES: List[Dict[str, Any]] = [
    {
        "id": "demo_aarav_badminton",
        "email": "aarav@demo.afterphive.app",
        "name": "Aarav Mehta",
        "city": "Bengaluru · Indiranagar",
        "bio": "Free after 6 PM most weekdays! Always down for fast badminton rallies or an easy 5K evening walk + filter coffee.",
        "hobbies": ["Badminton", "Evening Walk", "Coffee & Walk", "Pickleball"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous"],
        "avatar_emoji": "🏸",
        "avatar_color": "#2EE59D",
        "welcome_reply": "Hey! Awesome match — are you up for a badminton session or an evening walk this week?",
    },
    {
        "id": "demo_maya_walk",
        "email": "maya@demo.afterphive.app",
        "name": "Maya Nair",
        "city": "Bengaluru · Koramangala",
        "bio": "Golden-hour walker, amateur street photographer & board game nerd. Looking for chill post-work walking buddies!",
        "hobbies": ["Evening Walk", "Photography", "Board Games", "Coffee & Walk", "Yoga"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🚶",
        "avatar_color": "#FF9F43",
        "welcome_reply": "Hi there! Always happy to meet another evening-walk & hobby buddy. What's your favorite spot after 5?",
    },
    {
        "id": "demo_rohan_football",
        "email": "rohan@demo.afterphive.app",
        "name": "Rohan Kapoor",
        "city": "Mumbai · Bandra",
        "bio": "Organizing 5v5 turf football & evening badminton doubles! Beginners and regulars equally welcome.",
        "hobbies": ["Football", "Badminton", "Running", "Gym Buddy", "Cricket"],
        "skill_level": "Intermediate",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "⚽",
        "avatar_color": "#38BDF8",
        "welcome_reply": "Yo! Let's hit the turf or badminton court soon — when do you usually wrap up work?",
    },
    {
        "id": "demo_priya_chess",
        "email": "priya@demo.afterphive.app",
        "name": "Priya Sharma",
        "city": "Bengaluru · HSR Layout",
        "bio": "1300 rapid on chess, love Catan & evening park walks to unwind after coding all day.",
        "hobbies": ["Chess", "Board Games", "Evening Walk", "Coding & Side Projects", "Table Tennis"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "♟️",
        "avatar_color": "#A78BFA",
        "welcome_reply": "Hey! Down for an over-the-board chess game at a cafe or an evening walk?",
    },
    {
        "id": "demo_kabir_guitar",
        "email": "kabir@demo.afterphive.app",
        "name": "Kabir Verma",
        "city": "Delhi · Hauz Khas",
        "bio": "Acoustic guitar jammers, weekend cyclists & sunset runners — let's build an after-5 crew!",
        "hobbies": ["Guitar & Jamming", "Cycling", "Running", "Evening Walk", "Foodie Walks"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Early Mornings (6–8 AM)", "Weekends", "Weekday Evenings (5–9 PM)"],
        "avatar_emoji": "🎸",
        "avatar_color": "#FB7185",
        "welcome_reply": "Hey! Stoked we matched — do you feel like a weekend ride/walk or an acoustic jam?",
    },
    {
        "id": "demo_zara_pickleball",
        "email": "zara@demo.afterphive.app",
        "name": "Zara Khan",
        "city": "Bengaluru · Indiranagar",
        "bio": "Obsessed with Pickleball & Badminton lately! Also love sketching in parks on Sunday afternoons.",
        "hobbies": ["Pickleball", "Badminton", "Tennis", "Sketching & Art", "Coffee & Walk"],
        "skill_level": "Beginner Friendly",
        "availability": ["Weekday Evenings (5–9 PM)", "Tonight / Spontaneous", "Weekends"],
        "avatar_emoji": "🏓",
        "avatar_color": "#FBBF24",
        "welcome_reply": "Yay! Have you tried pickleball yet or are you team badminton? Let's book a court!",
    },
    {
        "id": "demo_dev_hoops",
        "email": "dev@demo.afterphive.app",
        "name": "Dev Patel",
        "city": "Ahmedabad · Navrangpura",
        "bio": "Half-court basketball at 6:30 PM, co-op gaming late evening, and weekend hikes.",
        "hobbies": ["Basketball", "Co-op Gaming", "Hiking", "Badminton", "Gym Buddy"],
        "skill_level": "Competitive",
        "availability": ["Weekday Evenings (5–9 PM)", "Weekends"],
        "avatar_emoji": "🏀",
        "avatar_color": "#F97316",
        "welcome_reply": "Let's go! Always looking for one more player after 6 PM. What games/sports are you playing this week?",
    },
    {
        "id": "demo_ananya_run",
        "email": "ananya@demo.afterphive.app",
        "name": "Ananya Iyer",
        "city": "Chennai · Adyar",
        "bio": "Easy-pace 5K runner, book club regular & evening beach walker. Zero pressure, good conversations!",
        "hobbies": ["Running", "Evening Walk", "Book Club", "Yoga", "Badminton"],
        "skill_level": "Casual / Just for Fun",
        "availability": ["Early Mornings (6–8 AM)", "Weekday Evenings (5–9 PM)"],
        "avatar_emoji": "🏃",
        "avatar_color": "#34D399",
        "welcome_reply": "Hi! Would love a chill evening walk or easy 5K run sometime this week!",
    },
]

STARTER_GROUPS: List[Dict[str, Any]] = [
    {
        "id": "group_badminton_after5",
        "title": "After-5 Badminton Doubles Squad",
        "hobby": "Badminton",
        "emoji": "🏸",
        "city": "Bengaluru · Indiranagar",
        "description": "Casual & intermediate evening doubles! Drop in when you're free after 6 PM — we split courts for free.",
        "next_session_text": "Today · 6:30 PM @ Smash Arena",
        "max_members": 16,
        "creator_id": "demo_aarav_badminton",
        "member_ids": ["demo_aarav_badminton", "demo_rohan_football", "demo_zara_pickleball", "demo_ananya_run"],
        "welcome_msg": "Booked 2 courts for 6:30 PM tonight! Tap 'I'm In' on the plan below if you're joining 🏸",
        "plan": {
            "hobby": "Badminton",
            "title": "Evening Doubles Rally (2 Courts)",
            "when_text": "Today · 6:30 PM",
            "location_text": "Smash Arena, Court 2 & 3",
            "rsvp_user_ids": ["demo_aarav_badminton", "demo_zara_pickleball"],
        },
    },
    {
        "id": "group_evening_walk_club",
        "title": "6:15 PM Sunset Walk & Chai Crew",
        "hobby": "Evening Walk",
        "emoji": "🚶",
        "city": "Bengaluru · Cubbon / HSR",
        "description": "Unplug after work! 45-min breezy walk followed by chai or filter coffee. Solo newcomers super welcome.",
        "next_session_text": "Daily · 6:15 PM @ Park Gate",
        "max_members": 25,
        "creator_id": "demo_maya_walk",
        "member_ids": ["demo_maya_walk", "demo_aarav_badminton", "demo_priya_chess", "demo_ananya_run"],
        "welcome_msg": "Weather looks amazing this evening — meeting near the main gate at 6:15 PM for an easy 4K loop!",
        "plan": {
            "hobby": "Evening Walk",
            "title": "Sunset 4K Park Loop + Chai",
            "when_text": "Today · 6:15 PM",
            "location_text": "Central Park Main Arch",
            "rsvp_user_ids": ["demo_maya_walk", "demo_priya_chess", "demo_ananya_run"],
        },
    },
    {
        "id": "group_turf_football_5v5",
        "title": "Midweek 5v5 Turf Football",
        "hobby": "Football",
        "emoji": "⚽",
        "city": "Mumbai · Bandra / Andheri",
        "description": "Friendly 5v5 & 6v6 under the floodlights! No ego, good passing, need 2-3 more players every week.",
        "next_session_text": "Thu & Sat · 7:30 PM",
        "max_members": 18,
        "creator_id": "demo_rohan_football",
        "member_ids": ["demo_rohan_football", "demo_dev_hoops", "demo_kabir_guitar"],
        "welcome_msg": "Floodlight slot locked for 7:30 PM! Who's in for 5v5?",
        "plan": {
            "hobby": "Football",
            "title": "5v5 Floodlight Turf Kickoff",
            "when_text": "Tomorrow · 7:30 PM",
            "location_text": "SkyTurf Rooftop Arena",
            "rsvp_user_ids": ["demo_rohan_football", "demo_dev_hoops"],
        },
    },
    {
        "id": "group_chess_boardgames",
        "title": "Board Games & Cafe Chess Night",
        "hobby": "Board Games",
        "emoji": "🎲",
        "city": "Bengaluru · Koramangala",
        "description": "Catan, Codenames, Avalon & rapid chess boards over iced coffee. Bring a game or just show up!",
        "next_session_text": "Fri · 6:45 PM @ BoardCafe",
        "max_members": 14,
        "creator_id": "demo_priya_chess",
        "member_ids": ["demo_priya_chess", "demo_maya_walk", "demo_kabir_guitar"],
        "welcome_msg": "Bringing Catan, Codenames & two chess clocks this Friday evening!",
        "plan": None,
    },
]


async def seed_starter_community_if_enabled() -> None:
    if (os.getenv("SEED_DEMO_PROFILES") or "true").strip().lower() == "false":
        return

    now_iso = datetime.now(timezone.utc).isoformat()
    seeded_users = 0
    for profile in STARTER_PROFILES:
        existing = await users_collection.find_one({"id": profile["id"]})
        if not existing:
            doc = {
                "_id": profile["id"],
                "id": profile["id"],
                "email": profile["email"],
                "password_hash": "",
                "name": profile["name"],
                "city": profile["city"],
                "bio": profile["bio"],
                "hobbies": profile["hobbies"],
                "skill_level": profile["skill_level"],
                "availability": profile["availability"],
                "looking_for": ["1-on-1 Buddy", "Group Squads"],
                "avatar_emoji": profile["avatar_emoji"],
                "avatar_color": profile["avatar_color"],
                "welcome_reply": profile["welcome_reply"],
                "onboarding_completed": True,
                "is_guest": False,
                "is_demo": True,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            await users_collection.insert_one(doc)
            seeded_users += 1

    seeded_groups = 0
    for grp in STARTER_GROUPS:
        existing_grp = await conversations_collection.find_one({"id": grp["id"]})
        if not existing_grp:
            conv_doc = {
                "_id": grp["id"],
                "id": grp["id"],
                "type": "group",
                "is_public": True,
                "title": grp["title"],
                "hobby": grp["hobby"],
                "emoji": grp["emoji"],
                "city": grp["city"],
                "description": grp["description"],
                "next_session_text": grp["next_session_text"],
                "max_members": grp["max_members"],
                "creator_id": grp["creator_id"],
                "member_ids": list(grp["member_ids"]),
                "last_message_text": grp["welcome_msg"],
                "last_message_at": now_iso,
                "created_at": now_iso,
                "updated_at": now_iso,
            }
            await conversations_collection.insert_one(conv_doc)

            msg_id_1 = f"msg_{grp['id']}_welcome"
            creator_profile = next(
                (p for p in STARTER_PROFILES if p["id"] == grp["creator_id"]),
                STARTER_PROFILES[0],
            )
            await messages_collection.insert_one(
                {
                    "_id": msg_id_1,
                    "id": msg_id_1,
                    "conversation_id": grp["id"],
                    "sender_id": creator_profile["id"],
                    "sender_name": creator_profile["name"],
                    "sender_emoji": creator_profile["avatar_emoji"],
                    "message_type": "text",
                    "text": grp["welcome_msg"],
                    "plan": None,
                    "created_at": now_iso,
                }
            )
            if grp.get("plan"):
                msg_id_2 = f"msg_{grp['id']}_plan"
                await messages_collection.insert_one(
                    {
                        "_id": msg_id_2,
                        "id": msg_id_2,
                        "conversation_id": grp["id"],
                        "sender_id": creator_profile["id"],
                        "sender_name": creator_profile["name"],
                        "sender_emoji": creator_profile["avatar_emoji"],
                        "message_type": "plan",
                        "text": f"📅 {grp['plan']['title']}",
                        "plan": grp["plan"],
                        "created_at": now_iso,
                    }
                )
            seeded_groups += 1

    if seeded_users or seeded_groups:
        logger.info(
            f"Seeded AfterPhive starter community ({seeded_users} hobby profiles, {seeded_groups} public squads)."
        )


async def ensure_starter_likes_for_user(user: Dict[str, Any]) -> None:
    """
    Give new users 2 friendly incoming hobby likes from compatible starter profiles
    so the free 'Who Wants to Play With You' inbox works immediately on day 1!
    """
    if user.get("is_demo"):
        return
    uid = str(user.get("id") or "")
    if not uid:
        return

    existing_incoming = await swipes_collection.count_documents({"target_id": uid})
    if existing_incoming > 0:
        return

    my_hobbies = {h.lower() for h in (user.get("hobbies") or [])}
    demos = await users_collection.find({"is_demo": True}).to_list(length=20)
    if not demos:
        return

    # Pick top 2 compatible demo profiles
    ranked = sorted(
        demos,
        key=lambda d: len(my_hobbies.intersection({h.lower() for h in (d.get("hobbies") or [])})),
        reverse=True,
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    for demo in ranked[:2]:
        demo_id = str(demo["id"])
        shared = [h for h in (demo.get("hobbies") or []) if h.lower() in my_hobbies]
        focus = shared[0] if shared else (demo.get("hobbies") or ["Evening Walk"])[0]
        swipe_id = f"sw_{demo_id}_{uid}"
        await swipes_collection.update_one(
            {"swiper_id": demo_id, "target_id": uid},
            {
                "$setOnInsert": {
                    "_id": swipe_id,
                    "id": swipe_id,
                    "swiper_id": demo_id,
                    "target_id": uid,
                    "action": "spark",
                    "note": f"Hey! Saw we're both into {focus} — down for a session after 5?",
                    "hobby_focus": focus,
                    "created_at": now_iso,
                }
            },
            upsert=True,
        )
