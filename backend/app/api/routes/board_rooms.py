"""Authenticated endpoints for multiplayer board rooms."""

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import Field

from app.api.deps import CurrentUser, DbSession, SESSION_COOKIE
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.rate_limit import enforce_limit, rate_limit
from app.core.security import hash_token
from app.db.session import SessionFactory
from app.schemas.base import CamelModel
from app.schemas.game_score import BoardGameType
from app.services import board_rooms
from app.services.auth import get_user_by_session
from app.services.realtime import ConnectionManager, room_manager

router = APIRouter(prefix="/games/rooms", tags=["board rooms"])
ws_router = APIRouter()
logger = logging.getLogger("app.board_rooms")


class CreateRoom(CamelModel):
    game_type: BoardGameType
    name: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=4, max_length=128)


class JoinRoom(CamelModel):
    password: str = Field(min_length=4, max_length=128)


class RoomAction(CamelModel):
    action: Literal["heartbeat", "close", "leave", "seat", "start", "move", "surrender", "chat", "start_vote", "vote"]
    payload: dict[str, Any] = Field(default_factory=dict)


@router.get("")
async def list_rooms(game_type: BoardGameType, db: DbSession, user: CurrentUser):
    return {"rooms": await board_rooms.list_rooms(db, game_type)}


@router.get("/active")
async def active_rooms(db: DbSession, user: CurrentUser):
    return {"rooms": await board_rooms.list_active_rooms(db)}


@router.post("", status_code=201, dependencies=[Depends(rate_limit("room-create", 20, 60))])
async def create_room(body: CreateRoom, db: DbSession, user: CurrentUser):
    enforce_limit(f"room-create-user:{user.id}", 10, 60)
    return {"room": await board_rooms.create_room(db, body.game_type, body.name, body.password, user)}


@router.post("/{room_id}/join", dependencies=[Depends(rate_limit("room-join", 30, 60))])
async def join_room(room_id: uuid.UUID, body: JoinRoom, db: DbSession, user: CurrentUser):
    enforce_limit(f"room-join-user:{user.id}", 10, 60)
    async with room_manager.lock(str(room_id)):
        return {"room": await board_rooms.join_room(db, room_id, body.password, user)}


@router.post("/{room_id}/action")
async def action(room_id: uuid.UUID, body: RoomAction, db: DbSession, user: CurrentUser):
    enforce_limit(f"room-{body.action}:{user.id}", 120 if body.action == "heartbeat" else 30, 60)
    async with room_manager.lock(str(room_id)):
        return await board_rooms.room_action(db, room_id, user, body.action, body.payload)


@ws_router.websocket("/ws/rooms/{room_id}")
async def room_socket(websocket: WebSocket, room_id: uuid.UUID):
    origin = websocket.headers.get("origin")
    token = websocket.cookies.get(SESSION_COOKIE)
    if (origin is not None and origin not in get_settings().frontend_origins) or not token:
        await websocket.close(code=1008)
        return
    async with room_manager.lock(str(room_id)):
        async with SessionFactory() as db:
            user = await get_user_by_session(db, token)
            if not user or user.must_change_password:
                await websocket.close(code=1008)
                return
            try:
                enforce_limit(f"room-socket:{user.id}", 60, 60)
                room = await board_rooms.room_action(db, room_id, user, "heartbeat", {})
            except AppError as exc:
                await websocket.close(code=1013 if exc.status_code == 429 else 1008)
                return
            if not await room_manager.connect(websocket, str(room_id), str(user.id), hash_token(token)):
                return
            if not await ConnectionManager._send(websocket, {"type": "room.updated", "room": room}):
                room_manager.disconnect(websocket)
                return
    try:
        while True:
            message = await websocket.receive_text()
            if len(message) > 256:
                await websocket.close(code=1009)
                break
            if message == "ping":
                async with SessionFactory() as db:
                    user = await get_user_by_session(db, token)
                if not user or user.must_change_password:
                    await websocket.close(code=1008)
                    break
                await websocket.send_text("pong")
    except WebSocketDisconnect:
        pass
    except Exception:
        logger.debug("Room WebSocket closed with error", exc_info=True)
    finally:
        room_manager.disconnect(websocket)
