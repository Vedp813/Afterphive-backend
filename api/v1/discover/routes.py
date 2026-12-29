from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, Query

from common.util.verify_user import get_current_user
from service.v1.chat import chat_service
from service.v1.matching import matching_service

router = APIRouter(prefix="/discover", tags=["Discovery & Swipes"])


@router.get("/feed", summary="Get hobby swipe deck ranked by user city -> nearest cities -> all cities")
async def discover_feed(
    hobby: Optional[str] = Query(default=None, description="Optional hobby filter e.g. Badminton"),
    city: Optional[str] = Query(default=None, description="Optional city filter"),
    limit: int = Query(default=35, ge=1, le=60),
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    cards = await matching_service.get_discovery_feed(
        current_user,
        hobby_filter=hobby,
        city_filter=city,
        limit=limit,
    )
    quota = await matching_service.get_daily_likes_status(
        str(current_user["id"]),
        tz_offset_minutes=tz_offset,
    )
    return {"items": cards, "count": len(cards), **quota}


@router.get("/tonight", summary="Live 'Happening Tonight' spontaneous beacons & 'Free Tonight' local players")
async def discover_tonight_beacons(
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.get_tonight_beacons(
        current_user,
        tz_offset_minutes=tz_offset,
    )


@router.post("/swipe", summary="Swipe right (like/spark) or left (pass) on a hobby profile")
async def swipe_profile(
    req: matching_service.SwipeRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await matching_service.perform_swipe(
        current_user,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.post("/rewind", summary="Free Rewind: undo your last skipped profile")
async def rewind_swipe(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await matching_service.rewind_last_pass(current_user)


@router.post("/reset-passes", summary="Free Deck Recycle: bring skipped profiles back into your feed")
async def reset_passes(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await matching_service.reset_passed_profiles(current_user)


@router.post("/reset-demo", summary="Pre-launch testing: reload all demo profiles into your swipe deck")
async def reset_demo(
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await matching_service.reset_demo_profiles_for_testing(
        current_user,
        tz_offset_minutes=tz_offset,
    )


@router.get("/likes-you", summary="Free 'Play Invites' — people who already swiped right on you")
async def likes_you(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await matching_service.get_who_liked_you(current_user)
    return {"items": items, "count": len(items)}


@router.get("/matches", summary="List all mutual hobby matches")
async def get_matches(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await matching_service.list_user_matches(current_user)
    return {"items": items, "count": len(items)}
