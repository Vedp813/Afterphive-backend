from collections import defaultdict
from typing import Any, Dict, Set

from fastapi import WebSocket


class ConnectionManager:
    """In-memory real-time WebSocket hub for 1-on-1/Group Hobby Chats and User Alerts (100% free)."""

    def __init__(self) -> None:
        # conversation_id -> set of active WebSocket connections
        self._rooms: Dict[str, Set[WebSocket]] = defaultdict(set)
        # user_id -> set of active personal notification WebSocket connections
        self._user_sockets: Dict[str, Set[WebSocket]] = defaultdict(set)

    async def connect(self, conversation_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._rooms[conversation_id].add(websocket)

    def disconnect(self, conversation_id: str, websocket: WebSocket) -> None:
        room = self._rooms.get(conversation_id)
        if room:
            room.discard(websocket)
            if not room:
                self._rooms.pop(conversation_id, None)

    async def broadcast(self, conversation_id: str, payload: Dict[str, Any]) -> None:
        room = list(self._rooms.get(conversation_id, set()))
        stale = []
        for ws in room:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(conversation_id, ws)

    async def connect_user(self, user_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._user_sockets[user_id].add(websocket)

    def disconnect_user(self, user_id: str, websocket: WebSocket) -> None:
        sockets = self._user_sockets.get(user_id)
        if sockets:
            sockets.discard(websocket)
            if not sockets:
                self._user_sockets.pop(user_id, None)

    async def send_to_user(self, user_id: str, payload: Dict[str, Any]) -> None:
        sockets = list(self._user_sockets.get(user_id, set()))
        stale = []
        for ws in sockets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect_user(user_id, ws)


ws_manager = ConnectionManager()
