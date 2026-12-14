"""Database-serialized multiplayer rooms with renewable presence leases."""

import asyncio
import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.security import hash_password, verify_password
from app.models import BoardRoom, User
from app.services import board_games, game_scores
from app.services.realtime import publish, room_manager

PRESENCE_TTL = timedelta(seconds=120)
TURN_LIMIT = timedelta(seconds=90)
VOTE_TTL = timedelta(seconds=60)
MAX_MEMBERS = 30
SIDES = {
    "chess": ("white", "black"),
    "xiangqi": ("red", "black"),
    "go": ("black", "white"),
    "caro": ("x", "o"),
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _finish_for_departure(data: dict, game_type: str, user_id: str, now: datetime) -> None:
    was_seated = user_id in data["seats"]
    if data["state"] and not data["state"]["terminal"] and user_id in data["seats"]:
        side = SIDES[game_type][data["seats"].index(user_id)]
        data["state"] = board_games.forfeit_room_game(game_type, data["state"], side)
        data["seats"] = [None, None]
        data["turnDeadline"] = None
        data["matchEndedAt"] = now.isoformat()
    else:
        data["seats"] = [None if seat == user_id else seat for seat in data["seats"]]
    if was_seated:
        data["ready"] = []


def _remove_member(data: dict, game_type: str, user_id: str, now: datetime) -> None:
    _finish_for_departure(data, game_type, user_id, now)
    data["members"] = [member for member in data["members"] if member["id"] != user_id]
    if data["hostId"] == user_id and data["members"]:
        data["hostId"] = data["members"][0]["id"]
    if data["vote"] and (data["vote"]["targetId"] == user_id or data["vote"]["creatorId"] == user_id):
        data["vote"] = None


def _expire_turn(data: dict, game_type: str, now: datetime) -> bool:
    state = data["state"]
    deadline = data.get("turnDeadline")
    if not state or state["terminal"] or not deadline or datetime.fromisoformat(deadline) > now:
        return False
    data["state"] = board_games.forfeit_room_game(game_type, state, state["turn"])
    data["seats"] = [None, None]
    data["ready"] = []
    data["turnDeadline"] = None
    data["endReason"] = "timeout"
    data["matchEndedAt"] = deadline
    return True


def _prune(data: dict, game_type: str, now: datetime) -> bool:
    timed_out = False
    expired = [
        member for member in data["members"]
        if datetime.fromisoformat(member["seenAt"]) <= now - PRESENCE_TTL
    ]
    for member in sorted(expired, key=lambda item: item["seenAt"]):
        timed_out |= _expire_turn(data, game_type, datetime.fromisoformat(member["seenAt"]) + PRESENCE_TTL)
        _remove_member(data, game_type, member["id"], datetime.fromisoformat(member["seenAt"]) + PRESENCE_TTL)
    timed_out |= _expire_turn(data, game_type, now)
    if data["state"] and not data["state"]["terminal"]:
        if not data.get("turnDeadline"):
            data["turnDeadline"] = (now + TURN_LIMIT).isoformat()
    else:
        data["turnDeadline"] = None
    vote = data["vote"]
    if vote and datetime.fromisoformat(vote["expiresAt"]) <= now:
        data["vote"] = None
    return timed_out


def _public(room: BoardRoom, data: dict) -> dict:
    return {
        "id": str(room.id),
        "name": room.name,
        "gameType": room.game_type,
        "hostId": data["hostId"],
        "members": [{"id": member["id"], "name": member["name"]} for member in data["members"]],
        "seats": data["seats"],
        "ready": data.get("ready", []),
        "state": data["state"],
        "initialState": board_games.create_game(room.game_type),
        "players": data["players"],
        "messages": data["messages"],
        "vote": data["vote"],
        "revision": data["revision"],
        "turnDeadline": data.get("turnDeadline"),
        "matchStartedAt": data.get("matchStartedAt"),
        "matchEndedAt": data.get("matchEndedAt"),
        "endReason": data.get("endReason"),
        "serverTime": _now().isoformat(),
    }


async def _locked(db: AsyncSession, room_id: uuid.UUID) -> BoardRoom:
    room = await db.scalar(select(BoardRoom).where(BoardRoom.id == room_id).with_for_update())
    if room is None:
        raise AppError("Không tìm thấy phòng chơi.", 404)
    return room


async def _save(db: AsyncSession, room: BoardRoom, data: dict, now: datetime) -> dict:
    previous = _public(room, room.data)
    data["revision"] += 1
    room.data = data
    room.updated_at = now
    await db.commit()
    current = _public(room, data)
    ignored = {"revision", "serverTime"}
    if {key: value for key, value in previous.items() if key not in ignored} != {
        key: value for key, value in current.items() if key not in ignored
    }:
        await room_manager.publish_room(current)
    if _is_active(previous["state"]) != _is_active(current["state"]):
        await publish("room.activity")
    return current


def _is_active(state: dict | None) -> bool:
    return bool(state and not state["terminal"])


async def _settle(db: AsyncSession, room: BoardRoom, data: dict, previous_state: dict | None) -> None:
    state = data["state"]
    if previous_state and not previous_state["terminal"] and state and state["terminal"]:
        await game_scores.record_pvp_result(db, room.game_type, state, data["players"], SIDES[room.game_type])


async def list_rooms(db: AsyncSession, game_type: str) -> list[dict]:
    if game_type not in SIDES:
        raise AppError("Trò chơi không hợp lệ.", 400)
    rooms = (await db.scalars(
        select(BoardRoom).where(BoardRoom.game_type == game_type).order_by(BoardRoom.updated_at.desc()).limit(100)
    )).all()
    cutoff = _now() - PRESENCE_TTL
    return [
        {"id": str(room.id), "name": room.name, "memberCount": sum(
            datetime.fromisoformat(member["seenAt"]) > cutoff for member in room.data["members"]
        )}
        for room in rooms if room.updated_at > cutoff
    ]


async def list_active_rooms(db: AsyncSession) -> list[dict]:
    now = _now()
    rooms = (await db.scalars(
        select(BoardRoom).where(BoardRoom.updated_at > now - PRESENCE_TTL).order_by(BoardRoom.updated_at.desc())
    )).all()
    result = []
    for room in rooms:
        data = deepcopy(room.data)
        _prune(data, room.game_type, now)
        if _is_active(data["state"]):
            result.append({
                "id": str(room.id),
                "name": room.name,
                "gameType": room.game_type,
                "players": data["players"],
                "memberCount": len(data["members"]),
            })
    return result


async def create_room(db: AsyncSession, game_type: str, name: str, password: str, user: User) -> dict:
    if game_type not in SIDES:
        raise AppError("Trò chơi không hợp lệ.", 400)
    name = name.strip()
    if not 1 <= len(name) <= 80 or not 4 <= len(password) <= 128:
        raise AppError("Tên phòng hoặc mật khẩu không hợp lệ.", 400)
    now = _now()
    user_id = str(user.id)
    data = {
        "hostId": user_id,
        "members": [{"id": user_id, "name": user.display_name, "seenAt": now.isoformat()}],
        "seats": [None, None],
        "ready": [],
        "state": None,
        "players": [],
        "messages": [],
        "vote": None,
        "banned": [],
        "revision": 0,
        "turnDeadline": None,
        "matchStartedAt": None,
        "matchEndedAt": None,
        "endReason": None,
    }
    password_hash = await asyncio.to_thread(hash_password, password)
    room = BoardRoom(game_type=game_type, name=name, password_hash=password_hash, data=data, updated_at=now)
    db.add(room)
    await db.commit()
    return _public(room, data)


async def join_room(db: AsyncSession, room_id: uuid.UUID, password: str, user: User) -> dict:
    room = await _locked(db, room_id)
    now = _now()
    data = deepcopy(room.data)
    previous_state = deepcopy(data["state"])
    timed_out = _prune(data, room.game_type, now)
    await _settle(db, room, data, previous_state)
    if not data["members"]:
        await db.delete(room)
        await db.commit()
        await room_manager.close_room(str(room_id))
        if _is_active(previous_state):
            await publish("room.activity")
        raise AppError("Phòng đã đóng.", 404)
    if timed_out or (_is_active(previous_state) and not _is_active(data["state"])):
        await _save(db, room, data, now)
        data = deepcopy(room.data)
    user_id = str(user.id)
    if user_id in data["banned"]:
        raise AppError("Bạn đã bị loại khỏi phòng.", 403)
    if not await asyncio.to_thread(verify_password, password, room.password_hash):
        raise AppError("Mật khẩu phòng không đúng.", 403)
    member = next((item for item in data["members"] if item["id"] == user_id), None)
    if member is None:
        if len(data["members"]) >= MAX_MEMBERS:
            raise AppError("Phòng đã đầy.", 409)
        data["members"].append({"id": user_id, "name": user.display_name, "seenAt": now.isoformat()})
    else:
        member.update(name=user.display_name, seenAt=now.isoformat())
    return await _save(db, room, data, now)


async def room_action(db: AsyncSession, room_id: uuid.UUID, user: User, action: str, payload: dict) -> dict:
    room = await _locked(db, room_id)
    now = _now()
    data = deepcopy(room.data)
    previous_state = deepcopy(data["state"])
    timed_out = _prune(data, room.game_type, now)
    await _settle(db, room, data, previous_state)
    if not data["members"]:
        await db.delete(room)
        await db.commit()
        await room_manager.close_room(str(room_id))
        if _is_active(previous_state):
            await publish("room.activity")
        raise AppError("Phòng đã đóng.", 404)
    if timed_out or (_is_active(previous_state) and not _is_active(data["state"])):
        await _save(db, room, data, now)
        data = deepcopy(room.data)
    user_id = str(user.id)
    member = next((item for item in data["members"] if item["id"] == user_id), None)
    if member is None:
        raise AppError("Bạn không còn trong phòng.", 403)
    if timed_out and action in ("move", "surrender"):
        raise AppError("Hết thời gian đi nước cờ.", 409)
    member.update(name=user.display_name, seenAt=now.isoformat())
    state = data["state"]
    active = state is not None and not state["terminal"]
    if action == "heartbeat":
        pass
    elif action == "close":
        if data["hostId"] != user_id:
            raise AppError("Chỉ chủ phòng có thể đóng phòng.", 403)
        if active and user_id in data["seats"]:
            _finish_for_departure(data, room.game_type, user_id, now)
            await _settle(db, room, data, state)
        await db.delete(room)
        await db.commit()
        await room_manager.close_room(str(room_id))
        if active:
            await publish("room.activity")
        return {"closed": True}
    elif action == "leave":
        if active and user_id in data["seats"]:
            raise AppError("Hãy đầu hàng trước khi rời phòng.", 409)
        _remove_member(data, room.game_type, user_id, now)
        if not data["members"]:
            await db.delete(room)
            await db.commit()
            await room_manager.close_room(str(room_id))
        else:
            await _save(db, room, data, now)
        return {"left": True}
    elif action == "seat":
        seat = payload.get("seat")
        if type(seat) is not int or seat not in (0, 1) or active:
            raise AppError("Không thể đổi ghế lúc này.", 409)
        if data["seats"][seat] not in (None, user_id):
            raise AppError("Ghế đã có người.", 409)
        if user_id in data["seats"] and data["seats"][seat] != user_id:
            raise AppError("Hãy rời ghế hiện tại trước.", 409)
        data["seats"][seat] = None if data["seats"][seat] == user_id else user_id
        data["ready"] = []
    elif action == "start":
        if active or None in data["seats"] or user_id not in data["seats"]:
            raise AppError("Cần hai người chơi để bắt đầu.", 409)
        ready = data.setdefault("ready", [])
        if user_id in ready:
            ready.remove(user_id)
        else:
            ready.append(user_id)
        if all(seat in ready for seat in data["seats"]):
            data["state"] = board_games.create_game(room.game_type)
            data["turnDeadline"] = (now + TURN_LIMIT).isoformat()
            data["matchStartedAt"] = now.isoformat()
            data["matchEndedAt"] = None
            data["endReason"] = None
            data["players"] = [
                {"id": seat, "name": next(item["name"] for item in data["members"] if item["id"] == seat)}
                for seat in data["seats"]
            ]
            data["ready"] = []
    elif action == "move":
        if not active or user_id not in data["seats"]:
            raise AppError("Bạn không đang chơi.", 403)
        if state["turn"] != SIDES[room.game_type][data["seats"].index(user_id)]:
            raise AppError("Chưa đến lượt của bạn.", 409)
        try:
            data["state"] = board_games.apply_room_move(room.game_type, state, payload.get("move"))
        except (ValueError, TypeError, IndexError, KeyError) as error:
            raise AppError("Nước đi không hợp lệ.", 400) from error
        if data["state"]["terminal"]:
            data["seats"] = [None, None]
            data["turnDeadline"] = None
            data["matchEndedAt"] = now.isoformat()
            await _settle(db, room, data, state)
        else:
            data["turnDeadline"] = (now + TURN_LIMIT).isoformat()
    elif action == "surrender":
        if not active or user_id not in data["seats"]:
            raise AppError("Bạn không đang chơi.", 403)
        side = SIDES[room.game_type][data["seats"].index(user_id)]
        data["state"] = board_games.forfeit_room_game(room.game_type, state, side)
        data["seats"] = [None, None]
        data["turnDeadline"] = None
        data["matchEndedAt"] = now.isoformat()
        await _settle(db, room, data, state)
    elif action == "chat":
        text = payload.get("message")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 1000:
            raise AppError("Tin nhắn không hợp lệ.", 400)
        data["messages"] = (data["messages"] + [{
            "id": str(uuid.uuid4()), "authorId": user_id, "authorName": user.display_name,
            "message": text.strip(), "createdAt": now.isoformat(),
        }])[-100:]
    elif action == "start_vote":
        target = payload.get("targetId")
        if data["hostId"] != user_id or data["vote"] or target == user_id:
            raise AppError("Không thể tạo bình chọn.", 403)
        if not any(item["id"] == target for item in data["members"]):
            raise AppError("Không tìm thấy thành viên.", 404)
        data["vote"] = {
            "creatorId": user_id, "targetId": target, "votes": {},
            "expiresAt": (now + VOTE_TTL).isoformat(),
        }
    elif action == "vote":
        vote = data["vote"]
        choice = payload.get("approve")
        if not vote or user_id == vote["targetId"] or type(choice) is not bool:
            raise AppError("Không thể bình chọn.", 403)
        if user_id in vote["votes"]:
            raise AppError("Bạn đã bình chọn.", 409)
        vote["votes"][user_id] = choice
        eligible = {item["id"] for item in data["members"] if item["id"] != vote["targetId"]}
        yes = sum(vote["votes"].get(item) is True for item in eligible)
        no = sum(vote["votes"].get(item) is False for item in eligible)
        needed = len(eligible) // 2 + 1
        if yes >= needed:
            target = vote["targetId"]
            data["banned"].append(target)
            _remove_member(data, room.game_type, target, now)
            data["vote"] = None
        elif no > len(eligible) - needed:
            data["vote"] = None
    else:
        raise AppError("Thao tác không hợp lệ.", 400)
    return await _save(db, room, data, now)


async def cleanup_rooms(db: AsyncSession) -> None:
    now = _now()
    room_ids = (await db.scalars(
        select(BoardRoom.id).where(or_(
            BoardRoom.updated_at <= now - PRESENCE_TTL,
            BoardRoom.data["turnDeadline"].as_string() <= now.isoformat(),
        )).limit(100)
    )).all()
    for room_id in room_ids:
        async with room_manager.lock(str(room_id)):
            room = await db.scalar(select(BoardRoom).where(BoardRoom.id == room_id).with_for_update())
            if room is None:
                await db.rollback()
                continue
            data = deepcopy(room.data)
            stale = room.updated_at <= now - PRESENCE_TTL
            previous_state = deepcopy(data["state"])
            timed_out = _prune(data, room.game_type, now)
            if not stale and not timed_out:
                await db.rollback()
                continue
            await _settle(db, room, data, previous_state)
            if stale:
                await db.delete(room)
                await db.commit()
                await room_manager.close_room(str(room_id))
                if _is_active(previous_state):
                    await publish("room.activity")
            else:
                await _save(db, room, data, now)
