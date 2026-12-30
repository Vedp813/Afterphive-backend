import asyncio
import json
import uuid
from collections import defaultdict
from typing import Any, Dict, Optional, Set

from fastapi import WebSocket

from config.log.logger import logger
from config.redis.redis_client import REDIS_URL, redis_client


class ConnectionManager:
    """
    Horizontally-scalable Real-Time WebSocket Hub:
    - Uses Redis Pub/Sub across multi-worker / multi-pod Uvicorn deployments when REDIS_URL is set.
    - Seamlessly falls back to zero-cost in-memory fan-out on single-instance free tiers.
    """

    def __init__(self) -> None:
        self._node_id = uuid.uuid4().hex[:12]
        self._rooms: Dict[str, Set[WebSocket]] = defaultdict(set)
        self._user_sockets: Dict[str, Set[WebSocket]] = defaultdict(set)
        self._user_room_sockets: Dict[str, Set[tuple[str, WebSocket]]] = defaultdict(set)
        self._socket_owner: Dict[WebSocket, str] = {}
        self._listener_task: Optional[asyncio.Task] = None

    def ensure_redis_subscriber(self) -> None:
        if not REDIS_URL or redis_client is None:
            return
        if self._listener_task is not None and not self._listener_task.done():
            return
        try:
            loop = asyncio.get_running_loop()
            self._listener_task = loop.create_task(self._redis_listen_loop())
        except RuntimeError:
            pass

    async def startup(self) -> None:
        self.ensure_redis_subscriber()

    async def shutdown(self) -> None:
        if self._listener_task is not None and not self._listener_task.done():
            self._listener_task.cancel()
            try:
                await self._listener_task
            except (asyncio.CancelledError, Exception):
                pass
        self._listener_task = None

    async def _redis_listen_loop(self) -> None:
        if redis_client is None:
            return
        try:
            pubsub = redis_client.pubsub()
            await pubsub.psubscribe("afterphive:ws:*")
            async for msg in pubsub.listen():
                if msg.get("type") not in ("pmessage", "message"):
                    continue
                raw_data = msg.get("data")
                if not isinstance(raw_data, str):
                    continue
                envelope = json.loads(raw_data)
                if envelope.get("origin") == self._node_id:
                    continue
                kind = envelope.get("kind")
                target = str(envelope.get("target") or "")
                payload = envelope.get("payload")
                if not target or not isinstance(payload, dict):
                    continue
                if kind == "room":
                    await self._deliver_local_room(target, payload)
                elif kind == "user":
                    await self._deliver_local_user(target, payload)
        except Exception as exc:
            logger.debug(f"Redis WS subscriber loop stopped ({exc}); local fan-out remains active.")

    async def connect(
        self,
        conversation_id: str,
        websocket: WebSocket,
        user_id: Optional[str] = None,
    ) -> None:
        await websocket.accept()
        self._rooms[conversation_id].add(websocket)
        if user_id:
            self._user_room_sockets[user_id].add((conversation_id, websocket))
            self._socket_owner[websocket] = user_id
        self.ensure_redis_subscriber()

    def disconnect(self, conversation_id: str, websocket: WebSocket) -> None:
        room = self._rooms.get(conversation_id)
        if room:
            room.discard(websocket)
            if not room:
                self._rooms.pop(conversation_id, None)
        uid = self._socket_owner.pop(websocket, None)
        if uid and uid in self._user_room_sockets:
            self._user_room_sockets[uid].discard((conversation_id, websocket))
            if not self._user_room_sockets[uid]:
                self._user_room_sockets.pop(uid, None)

    async def disconnect_room(self, conversation_id: str) -> None:
        room_sockets = list(self._rooms.get(conversation_id, set()))
        for ws in room_sockets:
            self.disconnect(conversation_id, ws)
            try:
                await ws.close(code=4403)
            except Exception:
                pass

    async def disconnect_all_for_user(self, user_id: str) -> None:
        notif_sockets = list(self._user_sockets.get(user_id, set()))
        for ws in notif_sockets:
            self.disconnect_user(user_id, ws)
            try:
                await ws.close(code=4401)
            except Exception:
                pass

        room_entries = list(self._user_room_sockets.get(user_id, set()))
        for conv_id, ws in room_entries:
            self.disconnect(conv_id, ws)
            try:
                await ws.close(code=4401)
            except Exception:
                pass

    async def _deliver_local_room(self, conversation_id: str, payload: Dict[str, Any]) -> None:
        room = list(self._rooms.get(conversation_id, set()))
        stale = []
        for ws in room:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(conversation_id, ws)

    async def broadcast(self, conversation_id: str, payload: Dict[str, Any]) -> None:
        await self._deliver_local_room(conversation_id, payload)
        if redis_client is not None:
            try:
                await redis_client.publish(
                    f"afterphive:ws:room:{conversation_id}",
                    json.dumps(
                        {
                            "origin": self._node_id,
                            "kind": "room",
                            "target": conversation_id,
                            "payload": payload,
                        }
                    ),
                )
            except Exception:
                pass

    async def connect_user(self, user_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._user_sockets[user_id].add(websocket)
        self.ensure_redis_subscriber()

    def disconnect_user(self, user_id: str, websocket: WebSocket) -> None:
        sockets = self._user_sockets.get(user_id)
        if sockets:
            sockets.discard(websocket)
            if not sockets:
                self._user_sockets.pop(user_id, None)

    async def _deliver_local_user(self, user_id: str, payload: Dict[str, Any]) -> None:
        sockets = list(self._user_sockets.get(user_id, set()))
        stale = []
        for ws in sockets:
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect_user(user_id, ws)

    async def send_to_user(self, user_id: str, payload: Dict[str, Any]) -> None:
        await self._deliver_local_user(user_id, payload)
        if redis_client is not None:
            try:
                await redis_client.publish(
                    f"afterphive:ws:user:{user_id}",
                    json.dumps(
                        {
                            "origin": self._node_id,
                            "kind": "user",
                            "target": user_id,
                            "payload": payload,
                        }
                    ),
                )
            except Exception:
                pass


ws_manager = ConnectionManager()
