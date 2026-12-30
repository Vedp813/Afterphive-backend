import uuid
from datetime import datetime, timezone

from config.db.mongo_db import (
    blocks_collection,
    community_collection,
    community_membership_collection,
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
from config.log.logger import logger


async def initialize_auth_indexes() -> None:
    """Create indexes across all AfterPhive collections (safe on both MongoDB Atlas and in-memory DB)."""
    logger.info("Initializing AfterPhive database indexes...")
    try:
        await users_collection.create_index("id", unique=True)
        await users_collection.create_index("email", unique=True)
        await deleted_users_collection.create_index("id", unique=True)
        await deleted_users_collection.create_index("expires_at", expireAfterSeconds=0)
        await users_collection.create_index([("location", "2dsphere")], sparse=True)
        await users_collection.create_index("hobbies")
        await users_collection.create_index([("city_base", 1), ("is_guest", 1)])
        await swipes_collection.create_index([("swiper_id", 1), ("target_id", 1)], unique=True)
        await swipes_collection.create_index("target_id")
        await matches_collection.create_index("user_ids")
        await conversations_collection.create_index("member_ids")
        await conversations_collection.create_index([("type", 1), ("is_public", 1)])
        await messages_collection.create_index([("conversation_id", 1), ("created_at", 1)])
        await messages_collection.create_index("plan.short_code", sparse=True)
        await blocks_collection.create_index([("blocker_id", 1), ("blocked_id", 1)], unique=True)
        await group_invites_collection.create_index([("group_id", 1), ("invitee_id", 1)], unique=True)
        await group_invites_collection.create_index([("invitee_id", 1), ("status", 1)])
        await reports_collection.create_index([("target_type", 1), ("target_id", 1)])
        await reports_collection.create_index(
            [("reporter_id", 1), ("target_type", 1), ("target_id", 1)],
            unique=True,
        )
        await password_resets_collection.create_index("email")
        await vouch_events_collection.create_index(
            [("message_id", 1), ("attendee_id", 1)],
            unique=True,
        )

        # Legacy indexes
        await community_collection.create_index("community", unique=True)
        await community_membership_collection.create_index("email", unique=True)
        logger.info("AfterPhive indexes ensured successfully.")
    except Exception as exc:
        logger.warning(f"Index initialization skipped or partial ({exc})")


async def register_user_and_membership_atomic(email: str) -> str:
    """Idempotent registration helper compatible with standalone Mongo, Atlas, and in-memory mode."""
    email = email.strip().lower()
    if "@" not in email:
        raise ValueError("Invalid email format")

    domain = email.split("@", 1)[1].lower()
    now_iso = datetime.now(timezone.utc).isoformat()

    existing_user = await users_collection.find_one({"email": email})
    if existing_user:
        return str(existing_user.get("id") or existing_user.get("_id"))

    uid = uuid.uuid4().hex[:24]
    name_guess = email.split("@", 1)[0].replace(".", " ").title()
    await users_collection.insert_one(
        {
            "_id": uid,
            "id": uid,
            "email": email,
            "name": name_guess,
            "bio": "",
            "city": "Nearby",
            "hobbies": [],
            "skill_level": "Casual / Just for Fun",
            "availability": ["Weekday Evenings (5–9 PM)"],
            "looking_for": ["1-on-1 Buddy", "Group Squads"],
            "avatar_emoji": "⚡",
            "avatar_color": "#2EE59D",
            "onboarding_completed": False,
            "is_guest": False,
            "is_demo": False,
            "created_at": now_iso,
            "updated_at": now_iso,
        }
    )

    await community_collection.update_one(
        {"community": domain},
        {"$setOnInsert": {"community": domain, "name": domain, "created_at": now_iso}},
        upsert=True,
    )
    await community_membership_collection.update_one(
        {"email": email},
        {
            "$setOnInsert": {
                "user_id": uid,
                "email": email,
                "community": domain,
                "joined_at": now_iso,
            }
        },
        upsert=True,
    )
    return uid
