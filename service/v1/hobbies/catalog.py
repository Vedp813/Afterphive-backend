from typing import Any, Dict, List

HOBBY_CATEGORIES: List[Dict[str, Any]] = [
    {
        "category": "Sports & Court",
        "icon": "🏸",
        "items": [
            {"name": "Badminton", "emoji": "🏸"},
            {"name": "Football", "emoji": "⚽"},
            {"name": "Basketball", "emoji": "🏀"},
            {"name": "Pickleball", "emoji": "🏓"},
            {"name": "Tennis", "emoji": "🎾"},
            {"name": "Cricket", "emoji": "🏏"},
            {"name": "Table Tennis", "emoji": "🏓"},
            {"name": "Volleyball", "emoji": "🏐"},
        ],
    },
    {
        "category": "Walks, Runs & Fitness",
        "icon": "🚶",
        "items": [
            {"name": "Evening Walk", "emoji": "🚶"},
            {"name": "Running", "emoji": "🏃"},
            {"name": "Cycling", "emoji": "🚴"},
            {"name": "Gym Buddy", "emoji": "🏋️"},
            {"name": "Hiking", "emoji": "🥾"},
            {"name": "Yoga", "emoji": "🧘"},
            {"name": "Swimming", "emoji": "🏊"},
            {"name": "Skating", "emoji": "🛼"},
        ],
    },
    {
        "category": "Games, Chai & Social",
        "icon": "♟️",
        "items": [
            {"name": "Chess", "emoji": "♟️"},
            {"name": "Board Games", "emoji": "🎲"},
            {"name": "Coffee & Walk", "emoji": "☕"},
            {"name": "Book Club", "emoji": "📚"},
            {"name": "Trivia & Quizzes", "emoji": "🧠"},
            {"name": "Foodie Walks", "emoji": "🍜"},
        ],
    },
    {
        "category": "Creative & Jamming",
        "icon": "🎸",
        "items": [
            {"name": "Guitar & Jamming", "emoji": "🎸"},
            {"name": "Photography", "emoji": "📸"},
            {"name": "Sketching & Art", "emoji": "🎨"},
            {"name": "Co-op Gaming", "emoji": "🎮"},
            {"name": "Coding & Side Projects", "emoji": "💻"},
        ],
    },
]

SKILL_LEVELS: List[str] = [
    "Casual / Just for Fun",
    "Beginner Friendly",
    "Intermediate",
    "Competitive",
]

AVAILABILITY_SLOTS: List[str] = [
    "Weekday Evenings (5–9 PM)",
    "Tonight / Spontaneous",
    "Early Mornings (6–8 AM)",
    "Weekends",
]

HOBBY_EMOJI_MAP: Dict[str, str] = {
    item["name"].lower(): item["emoji"]
    for cat in HOBBY_CATEGORIES
    for item in cat["items"]
}


def emoji_for_hobby(hobby: str) -> str:
    return HOBBY_EMOJI_MAP.get((hobby or "").strip().lower(), "⚡")


def serialize_user(user: Dict[str, Any], include_private: bool = False) -> Dict[str, Any]:
    uid = str(user.get("id") or user.get("_id") or "")
    hobbies: List[str] = [str(h).strip() for h in (user.get("hobbies") or []) if str(h).strip()]
    photos: List[str] = [str(p).strip() for p in (user.get("photos") or []) if str(p).strip()][:2]
    data: Dict[str, Any] = {
        "id": uid,
        "name": user.get("name") or "AfterPhiver",
        "bio": user.get("bio") or "",
        "city": user.get("city") or "Nearby",
        "hobbies": hobbies,
        "photos": photos,
        "skill_level": user.get("skill_level") or "Casual / Just for Fun",
        "availability": user.get("availability") or ["Weekday Evenings (5–9 PM)"],
        "looking_for": user.get("looking_for") or ["1-on-1 Buddy", "Group Squads"],
        "avatar_emoji": user.get("avatar_emoji") or (emoji_for_hobby(hobbies[0]) if hobbies else "⚡"),
        "avatar_color": user.get("avatar_color") or "#2EE59D",
        "onboarding_completed": bool(user.get("onboarding_completed", bool(hobbies))),
        "is_demo": bool(user.get("is_demo", False)),
        "is_guest": bool(user.get("is_guest", False)),
        "created_at": str(user.get("created_at") or ""),
    }
    if include_private:
        data["email"] = user.get("email") or ""
    return data
