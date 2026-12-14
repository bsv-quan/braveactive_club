"""Single-process WebSocket hub for community events, notices and presence."""

import asyncio
import contextlib
import logging
from typing import Any
from weakref import WeakValueDictionary

from fastapi import WebSocket

logger = logging.getLogger("app.realtime")

MAX_CONNECTIONS = 500


class ConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[WebSocket, str | None] = {}
        self._session_hashes: dict[WebSocket, str | None] = {}

    @property
    def size(self) -> int:
        return len(self._connections)

    def can_accept(self) -> bool:
        return len(self._connections) < MAX_CONNECTIONS

    @property
    def online_user_ids(self) -> set[str]:
        return {user_id for user_id in self._connections.values() if user_id is not None}

    async def connect(
        self,
        websocket: WebSocket,
        user_id: str | None = None,
        session_hash: str | None = None,
    ) -> None:
        await websocket.accept()
        was_online = user_id is not None and user_id in self.online_user_ids
        self._connections[websocket] = user_id
        self._session_hashes[websocket] = session_hash
        if user_id is not None and not was_online:
            await self.broadcast("presence.changed", userId=user_id, online=True)

    async def disconnect(self, websocket: WebSocket) -> None:
        user_id = self._connections.pop(websocket, None)
        self._session_hashes.pop(websocket, None)
        if user_id is not None and user_id not in self.online_user_ids:
            await self.broadcast("presence.changed", userId=user_id, online=False)

    async def invalidate_session(self, session_hash: str) -> None:
        """Close sockets authenticated with a session that has just been revoked."""
        sockets = [ws for ws, value in self._session_hashes.items() if value == session_hash]
        for websocket in sockets:
            with contextlib.suppress(Exception):
                await websocket.close(code=1008)
            await self.disconnect(websocket)
        await room_manager.invalidate_session(session_hash)

    async def send_to_user(self, user_id: str, event: dict[str, Any]) -> None:
        """Deliver a private event to every connected session for one user."""
        sockets = [ws for ws, connected_user in self._connections.items() if connected_user == user_id]
        results = await asyncio.gather(*(self._send(ws, event) for ws in sockets), return_exceptions=True)
        for ws, ok in zip(sockets, results):
            if ok is not True:
                await self.disconnect(ws)

    async def broadcast(self, event_type: str, **payload: Any) -> None:
        """Broadcast a system event to all feed subscribers."""
        await self.broadcast_event({"type": event_type, **payload})

    async def broadcast_event(self, event: dict[str, Any]) -> None:
        if not self._connections:
            return
        connections = list(self._connections)
        results = await asyncio.gather(*(self._send(ws, event) for ws in connections), return_exceptions=True)
        for ws, ok in zip(connections, results):
            if ok is not True:
                await self.disconnect(ws)

    @staticmethod
    async def _send(websocket: WebSocket, event: dict[str, Any]) -> bool:
        try:
            await asyncio.wait_for(websocket.send_json(event), timeout=5)
            return True
        except Exception:
            with contextlib.suppress(Exception):
                await websocket.close()
            return False


manager = ConnectionManager()


class RoomConnectionManager:
    def __init__(self) -> None:
        self._connections: dict[WebSocket, tuple[str, str, str]] = {}
        self._locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()

    def lock(self, room_id: str) -> asyncio.Lock:
        lock = self._locks.get(room_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[room_id] = lock
        return lock

    async def connect(self, websocket: WebSocket, room_id: str, user_id: str, session_hash: str) -> bool:
        if len(self._connections) >= MAX_CONNECTIONS:
            await websocket.close(code=1013)
            return False
        await websocket.accept()
        self._connections[websocket] = (room_id, user_id, session_hash)
        return True

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.pop(websocket, None)

    async def _close(self, websocket: WebSocket, code: int = 1000) -> None:
        self.disconnect(websocket)
        with contextlib.suppress(Exception):
            await websocket.close(code=code)

    async def invalidate_session(self, session_hash: str) -> None:
        sockets = [ws for ws, (_, _, value) in self._connections.items() if value == session_hash]
        await asyncio.gather(*(self._close(ws, 1008) for ws in sockets))

    async def publish_room(self, room: dict[str, Any]) -> None:
        members = {member["id"] for member in room["members"]}
        sockets = [(ws, user_id) for ws, (room_id, user_id, _) in self._connections.items() if room_id == room["id"]]
        for websocket, user_id in sockets:
            if user_id not in members:
                await ConnectionManager._send(websocket, {"type": "room.removed"})
                await self._close(websocket, 1008)
        recipients = [ws for ws, user_id in sockets if user_id in members]
        results = await asyncio.gather(
            *(ConnectionManager._send(ws, {"type": "room.updated", "room": room}) for ws in recipients),
            return_exceptions=True,
        )
        for websocket, result in zip(recipients, results):
            if result is not True:
                logger.warning("Failed to deliver room update")
                await self._close(websocket)

    async def close_room(self, room_id: str) -> None:
        sockets = [ws for ws, (connected_room, _, _) in self._connections.items() if connected_room == room_id]
        await asyncio.gather(*(ConnectionManager._send(ws, {"type": "room.closed"}) for ws in sockets))
        await asyncio.gather(*(self._close(ws) for ws in sockets))


room_manager = RoomConnectionManager()


async def publish(event_type: str, **payload: Any) -> None:
    """Broadcast a typed event, e.g. ``publish("post.created", post=...)``."""
    await manager.broadcast_event({"type": event_type, **payload})


async def publish_to_user(user_id: str, event_type: str, **payload: Any) -> None:
    await manager.send_to_user(user_id, {"type": event_type, **payload})
