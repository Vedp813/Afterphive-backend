from collections import defaultdict
from typing import Any, Dict, Set

from fastapi import WebSocket


class ConnectionManager:
    """In-memory real-time WebSocket hub for 1-on-1 and Group Hobby Chats (100% free)."""

    def __init__(self) -> None:
        # conversation_id -> set of active WebSocket connections
        self._rooms: Dict[str, Set[WebSocket]] = defaultdict(set)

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


ws_manager = ConnectionManager()
