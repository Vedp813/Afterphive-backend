from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect

from common.util.verify_user import verify_ws_token
from config.db.mongo_db import conversations_collection, users_collection
from service.v1.chat import chat_service
from service.v1.realtime.ws_manager import ws_manager

router = APIRouter(tags=["Realtime WebSocket"])


@router.websocket("/ws/chat/{conversation_id}")
async def chat_websocket_endpoint(
    websocket: WebSocket,
    conversation_id: str,
    token: str = Query(default=""),
):
    user = await verify_ws_token(token)
    if not user:
        await websocket.close(code=4401)
        return

    conv = await conversations_collection.find_one({"id": conversation_id})
    if not conv or conv.get("moderation_hidden"):
        await websocket.close(code=4404)
        return

    uid = str(user["id"])
    members = [str(x) for x in (conv.get("member_ids") or [])]
    if uid not in members and not conv.get("is_public"):
        await websocket.close(code=4403)
        return

    blocked_ids = await chat_service._get_blocked_ids(uid)
    if conv.get("type") == "direct":
        others = [m for m in members if m != uid]
        if any(o in blocked_ids for o in others):
            await websocket.close(code=4403)
            return
        for oid in others:
            partner_doc = await users_collection.find_one({"id": oid})
            if partner_doc and partner_doc.get("moderation_hidden"):
                await websocket.close(code=4403)
                return
    elif uid not in members:
        creator_uid = str(conv.get("creator_id") or "")
        if creator_uid in blocked_ids:
            await websocket.close(code=4403)
            return
        if creator_uid:
            creator_doc = await users_collection.find_one({"id": creator_uid})
            if creator_doc and creator_doc.get("moderation_hidden"):
                await websocket.close(code=4403)
                return

    await ws_manager.connect(conversation_id, websocket, user_id=uid)
    try:
        while True:
            payload = await websocket.receive_json()
            live_user = await verify_ws_token(token)
            live_conv = await conversations_collection.find_one({"id": conversation_id})
            if not live_user or not live_conv or live_conv.get("moderation_hidden"):
                ws_manager.disconnect(conversation_id, websocket)
                await websocket.close(code=4401)
                return
            action = payload.get("action") or "message"
            if action == "typing":
                await ws_manager.broadcast(
                    conversation_id,
                    {
                        "event": "typing",
                        "data": {
                            "user_id": uid,
                            "user_name": live_user.get("name") or "Buddy",
                        },
                    },
                )
            elif action == "ping":
                await websocket.send_json({"event": "pong"})
            elif action == "message":
                text = (payload.get("text") or "").strip()
                if text:
                    await chat_service.send_message(
                        live_user,
                        conversation_id,
                        chat_service.SendMessageRequest(text=text, message_type="text"),
                    )
    except WebSocketDisconnect:
        ws_manager.disconnect(conversation_id, websocket)
    except Exception:
        ws_manager.disconnect(conversation_id, websocket)


@router.websocket("/ws/notifications")
async def user_notifications_websocket(
    websocket: WebSocket,
    token: str = Query(default=""),
):
    user = await verify_ws_token(token)
    if not user:
        await websocket.close(code=4401)
        return

    uid = str(user["id"])
    await ws_manager.connect_user(uid, websocket)
    try:
        while True:
            payload = await websocket.receive_json()
            live_user = await verify_ws_token(token)
            if not live_user:
                ws_manager.disconnect_user(uid, websocket)
                await websocket.close(code=4401)
                return
            if payload.get("action") == "ping":
                await websocket.send_json({"event": "pong"})
    except WebSocketDisconnect:
        ws_manager.disconnect_user(uid, websocket)
    except Exception:
        ws_manager.disconnect_user(uid, websocket)
