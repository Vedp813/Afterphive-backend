from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query

from common.util.verify_user import get_current_user
from service.v1.matching import matching_service

router = APIRouter(prefix="/discover", tags=["Discovery & Swipes"])


@router.get("/feed", summary="Get Tinder-style hobby swipe deck ranked by hobby compatibility")
async def discover_feed(
    hobby: Optional[str] = Query(default=None, description="Optional hobby filter e.g. Badminton"),
    city: Optional[str] = Query(default=None, description="Optional city filter"),
    limit: int = Query(default=25, ge=1, le=50),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    cards = await matching_service.get_discovery_feed(
        current_user,
        hobby_filter=hobby,
        city_filter=city,
        limit=limit,
    )
    return {"items": cards, "count": len(cards)}


@router.post("/swipe", summary="Swipe right (like/spark) or left (pass) on a hobby profile")
async def swipe_profile(
    req: matching_service.SwipeRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await matching_service.perform_swipe(current_user, req)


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


@router.get("/likes-you", summary="Free 'Who Wants to Play With You' — people who already swiped right on you")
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
