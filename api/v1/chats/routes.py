from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Query, status

from common.util.verify_user import get_current_user
from service.v1.chat import chat_service

router = APIRouter(tags=["Chats & Group Squads"])


@router.get("/chats", summary="List my 1-on-1 and group conversations")
async def list_chats(
    kind: Optional[str] = Query(default=None, description="'direct' or 'group'"),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.list_my_conversations(current_user, kind=kind)
    return {"items": items, "count": len(items)}


@router.post("/chats/direct", summary="Start or fetch a 1-on-1 chat with another user")
async def start_direct_chat(
    req: chat_service.StartDirectChatRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.start_or_get_direct_chat(current_user, req.target_user_id)


@router.get("/chats/{conversation_id}", summary="Get conversation metadata and member previews")
async def get_chat_detail(
    conversation_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.get_conversation_detail(current_user, conversation_id)


@router.get("/chats/{conversation_id}/messages", summary="Fetch messages in a 1-on-1 or group chat")
async def list_chat_messages(
    conversation_id: str,
    limit: int = Query(default=80, ge=1, le=200),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.get_messages(current_user, conversation_id, limit=limit)
    return {"items": items, "count": len(items)}


@router.post(
    "/chats/{conversation_id}/messages",
    status_code=status.HTTP_201_CREATED,
    summary="Send a text message or Meetup Plan Card into a 1-on-1 or group chat",
)
async def post_chat_message(
    conversation_id: str,
    req: chat_service.SendMessageRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.send_message(current_user, conversation_id, req)


@router.post(
    "/chats/{conversation_id}/messages/{message_id}/rsvp",
    summary="Toggle 'I'm In!' RSVP or Waitlist on an interactive Meetup Plan card",
)
async def rsvp_meetup_plan(
    conversation_id: str,
    message_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.toggle_plan_rsvp(current_user, conversation_id, message_id)


@router.post(
    "/chats/{conversation_id}/notifications",
    summary="Set per-conversation push notification mode ('plans_only', 'all', or 'muted')",
)
async def update_chat_notification_mode(
    conversation_id: str,
    req: chat_service.SetNotificationModeRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.set_conversation_notification_mode(
        current_user,
        conversation_id,
        req,
    )


@router.get("/groups", summary="Discover public Hobby Group Chats & Sports Squads")
async def discover_groups(
    hobby: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    items = await chat_service.list_public_groups(current_user, hobby_filter=hobby, search_query=q)
    return {"items": items, "count": len(items)}


@router.post(
    "/groups",
    status_code=status.HTTP_201_CREATED,
    summary="Create a new Public Hobby Squad or Friends Group Chat",
)
async def create_group(
    req: chat_service.CreateGroupRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.create_group_conversation(current_user, req)


@router.post("/groups/{group_id}/join", summary="Join a public Hobby Squad in 1 tap")
async def join_public_group(
    group_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.join_group(current_user, group_id)


@router.post("/groups/{group_id}/members", summary="Invite matched buddies into a group chat")
async def invite_group_members(
    group_id: str,
    req: chat_service.AddGroupMembersRequest,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.add_members_to_group(current_user, group_id, req)


@router.post("/groups/{group_id}/leave", summary="Leave a group chat")
async def leave_group_chat(
    group_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user),
):
    return await chat_service.leave_group(current_user, group_id)
