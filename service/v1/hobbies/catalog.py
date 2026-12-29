import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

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

CANONICAL_HOBBY_NAMES: Dict[str, str] = {
    item["name"].lower(): item["name"]
    for cat in HOBBY_CATEGORIES
    for item in cat["items"]
}

HOBBY_EMOJI_MAP: Dict[str, str] = {
    item["name"].lower(): item["emoji"]
    for cat in HOBBY_CATEGORIES
    for item in cat["items"]
}

MAX_CUSTOM_HOBBY_LEN = 28


def normalize_hobby_tag(raw: str) -> str:
    """
    Canonicalize standard hobbies ('badminton' -> 'Badminton') and clean custom
    activities (replace underscores, collapse whitespace, Title-Case, cap at 28 chars).
    """
    val = (raw or "").replace("_", " ").strip()
    val = re.sub(r"\s+", " ", val)
    if not val:
        return ""
    lower = val.lower()
    if lower in CANONICAL_HOBBY_NAMES:
        return CANONICAL_HOBBY_NAMES[lower]
    trimmed = val[:MAX_CUSTOM_HOBBY_LEN].strip()
    if not trimmed:
        return ""
    # Preserve acronyms like '5K' or 'DIY' while title-casing lowercase words
    words = [w if (w.isupper() and len(w) <= 4) or any(ch.isdigit() for ch in w) else w.capitalize() for w in trimmed.split(" ")]
    return " ".join(words)


def clean_hobby_list(raw_list: List[str], max_items: int = 20) -> List[str]:
    seen = set()
    cleaned: List[str] = []
    for item in raw_list:
        norm = normalize_hobby_tag(str(item or ""))
        if norm and norm.lower() not in seen:
            seen.add(norm.lower())
            cleaned.append(norm)
    return cleaned[:max_items]


def emoji_for_hobby(hobby: str) -> str:
    return HOBBY_EMOJI_MAP.get((hobby or "").strip().lower(), "⚡")


def _parse_utc(raw: Any) -> Optional[datetime]:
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


def compute_reliability_badge(verified_meetups: int, show_ups: int) -> str:
    if verified_meetups <= 0:
        return "New to AfterPhive"
    pct = min(100, max(0, int(round((show_ups / max(1, verified_meetups)) * 100))))
    noun = "Meetup" if verified_meetups == 1 else "Meetups"
    return f"{verified_meetups} {noun} · {pct}% Show-Up"


def serialize_user(user: Dict[str, Any], include_private: bool = False) -> Dict[str, Any]:
    uid = str(user.get("id") or user.get("_id") or "")
    hobbies: List[str] = clean_hobby_list([str(h) for h in (user.get("hobbies") or [])])
    photos: List[str] = [str(p).strip() for p in (user.get("photos") or []) if str(p).strip()][:2]

    verified_meetups = int(user.get("verified_meetups_count") or 0)
    show_up_count = int(user.get("show_up_count") or 0)

    until_dt = _parse_utc(user.get("free_tonight_until"))
    now_utc = datetime.now(timezone.utc)
    is_free_tonight = bool(until_dt and until_dt > now_utc)
    free_tonight_text = (user.get("free_tonight_text") or "").strip() if is_free_tonight else ""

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
        "avatar_color": user.get("avatar_color") or "#FF6B4A",
        "onboarding_completed": bool(user.get("onboarding_completed", bool(hobbies))),
        "is_demo": bool(user.get("is_demo", False)),
        "is_guest": bool(user.get("is_guest", False)),
        "verified_meetups_count": verified_meetups,
        "show_up_count": show_up_count,
        "reliability_label": compute_reliability_badge(verified_meetups, show_up_count),
        "is_free_tonight": is_free_tonight,
        "free_tonight_text": free_tonight_text,
        "free_tonight_until": until_dt.isoformat() if is_free_tonight and until_dt else "",
        "created_at": str(user.get("created_at") or ""),
    }
    if include_private:
        data["email"] = user.get("email") or ""
    return data
