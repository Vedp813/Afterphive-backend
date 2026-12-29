from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, Query

from common.util.verify_user import get_current_user
from service.v1.hobbies.catalog import (
    AVAILABILITY_SLOTS,
    HOBBY_CATEGORIES,
    SKILL_LEVELS,
    serialize_user,
)
from service.v1.location.cities import search_cities
from service.v1.profile import profile_service

router = APIRouter(tags=["Profile & Hobbies"])


@router.get("/hobbies", summary="Get curated AfterPhive hobbies, skill levels, and availability slots")
async def list_hobby_catalog():
    return {
        "categories": HOBBY_CATEGORIES,
        "skill_levels": SKILL_LEVELS,
        "availability_slots": AVAILABILITY_SLOTS,
    }


@router.get("/cities", summary="Search global cities and neighborhoods for area-based matching")
async def list_global_cities(q: Optional[str] = Query(default=None)):
    items = search_cities(q)
    return {"items": items, "count": len(items)}


@router.get("/profile/me", summary="Get my full profile")
async def get_my_profile(current_user: Dict[str, Any] = Depends(get_current_user)):
    return serialize_user(current_user, include_private=True)


@router.patch("/profile/me", summary="Update hobbies, bio, city, availability, and vibe")
async def patch_my_profile(
    req: profile_service.UpdateProfileRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.update_my_profile(current_user, req)


@router.post("/profile/free-tonight", summary="Toggle 'Free Tonight?' live spontaneous flare (auto-expires 11 PM local)")
async def toggle_free_tonight(
    req: profile_service.FreeTonightRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.set_free_tonight_flare(
        current_user,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.get("/profile/{user_id}", summary="Get public profile and compatibility score for another user")
async def get_other_profile(
    user_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.get_user_profile(current_user, user_id)


@router.post("/safety/block", summary="Block a user from swipe deck and chats")
async def block_user_endpoint(
    req: profile_service.SafetyActionRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.block_user(current_user, req)


@router.post("/safety/report", summary="Report a user, group squad, or message for UGC moderation")
async def report_user_endpoint(
    req: profile_service.SafetyActionRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.report_user(current_user, req)


@router.post("/profile/fcm-token", summary="Register device FCM token for push notifications")
async def register_device_token(
    req: profile_service.FcmTokenRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.register_fcm_token(current_user, req)


@router.post("/profile/fcm-token/remove", summary="Remove device FCM token on sign out")
async def remove_device_token(
    req: profile_service.FcmTokenRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await profile_service.unregister_fcm_token(current_user, req)
