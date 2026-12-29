from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, Query, status

from common.util.verify_user import get_current_user
from service.v1.chat import chat_service

router = APIRouter(tags=["Chats & Group Squads"])


@router.get("/chats", summary="List my 1-on-1 and group conversations")
async def list_chats(
    kind: Optional[str] = Query(default=None, description="'direct' or 'group'"),
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.list_my_conversations(
        current_user,
        kind=kind,
        tz_offset_minutes=tz_offset,
    )
    return {"items": items, "count": len(items)}


@router.post("/chats/direct", summary="Start or fetch a 1-on-1 chat with another user")
async def start_direct_chat(
    req: chat_service.StartDirectChatRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.start_or_get_direct_chat(
        current_user,
        req.target_user_id,
        tz_offset_minutes=tz_offset,
    )


@router.get("/chats/{conversation_id}", summary="Get conversation metadata and member previews")
async def get_chat_detail(
    conversation_id: str,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.get_conversation_detail(
        current_user,
        conversation_id,
        tz_offset_minutes=tz_offset,
    )


@router.post("/chats/{conversation_id}/read", summary="Persist server read cursor for unread badge sync")
async def mark_chat_read(
    conversation_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.mark_conversation_read(current_user, conversation_id)


@router.get("/chats/{conversation_id}/messages", summary="Fetch messages in a 1-on-1 or group chat")
async def list_chat_messages(
    conversation_id: str,
    limit: int = Query(default=80, ge=1, le=200),
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.get_messages(
        current_user,
        conversation_id,
        limit=limit,
        tz_offset_minutes=tz_offset,
    )
    return {"items": items, "count": len(items)}


@router.post(
    "/chats/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    summary="Send a text message or Meetup Plan Card into a 1-on-1 or group chat",
)
async def post_chat_message(
    conversation_id: str,
    req: chat_service.SendMessageRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.send_message(
        current_user,
        conversation_id,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.post(
    "/chats/{conversation_id}/messages/{message_id}/rsvp",
    summary="Toggle atomic 'I'm In!' RSVP or Waitlist on an interactive Meetup Plan card",
)
async def rsvp_meetup_plan(
    conversation_id: str,
    message_id: str,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.toggle_plan_rsvp(
        current_user,
        conversation_id,
        message_id,
        tz_offset_minutes=tz_offset,
    )


@router.post(
    "/chats/{conversation_id}/messages/{message_id}/vouch",
    summary="Post-Game 'GG' Show-Up Vouch: award +1 Show-Up Streak to players who attended",
)
async def vouch_meetup_plan(
    conversation_id: str,
    message_id: str,
    req: chat_service.VouchPlanRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.vouch_plan_attendance(
        current_user,
        conversation_id,
        message_id,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.post(
    "/chats/{conversation_id}/notifications",
    summary="Set per-conversation push notification mode ('plans_only', 'all', or 'muted')",
)
async def update_chat_notification_mode(
    conversation_id: str,
    req: chat_service.SetNotificationModeRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.set_conversation_notification_mode(
        current_user,
        conversation_id,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.get("/groups", summary="Discover public Hobby Group Chats & Sports Squads")
async def discover_groups(
    hobby: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.list_public_groups(
        current_user,
        hobby_filter=hobby,
        search_query=q,
        tz_offset_minutes=tz_offset,
    )
    return {"items": items, "count": len(items)}


@router.post(
    "/groups",
    status_code=status.HTTP_201_CREATED,
    summary="Create a new Public Hobby Squad or Friends Group Chat",
)
async def create_group(
    req: chat_service.CreateGroupRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.create_group_conversation(
        current_user,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.get("/groups/invites/pending", summary="List pending opt-in Squad invites from mutual matches")
async def get_pending_group_invites(
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.list_my_group_invites(current_user)
    return {"items": items, "count": len(items)}


@router.post("/groups/invites/{invite_id}/respond", summary="Accept or decline a Squad invite")
async def respond_group_invite(
    invite_id: str,
    req: chat_service.GroupInviteRespondRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.respond_to_group_invite(
        current_user,
        invite_id,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.post("/groups/{group_id}/join", summary="Join a public Hobby Squad in 1 tap")
async def join_public_group(
    group_id: str,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.join_group(
        current_user,
        group_id,
        tz_offset_minutes=tz_offset,
    )


@router.post("/groups/{group_id}/members", summary="Send opt-in Squad invites to mutual matches")
async def invite_group_members(
    group_id: str,
    req: chat_service.AddGroupMembersRequest,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.add_members_to_group(
        current_user,
        group_id,
        req,
        tz_offset_minutes=tz_offset,
    )


@router.post("/groups/{group_id}/leave", summary="Leave a group chat")
async def leave_group_chat(
    group_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.leave_group(current_user, group_id)


@router.get("/plans/{short_code}", summary="Public Game Pass metadata for share links & deep links")
async def get_public_game_pass(
    short_code: str,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
):
    return await chat_service.get_plan_by_short_code(
        short_code,
        tz_offset_minutes=tz_offset,
    )


@router.post("/plans/{short_code}/rsvp", summary="1-tap 'Request Spot' / RSVP directly from Tonight Beacon or Game Pass")
async def rsvp_by_game_pass(
    short_code: str,
    tz_offset: int = Header(default=0, alias="X-Timezone-Offset-Minutes"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.rsvp_plan_by_short_code(
        current_user,
        short_code,
        tz_offset_minutes=tz_offset,
    )
