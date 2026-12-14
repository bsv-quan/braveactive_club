"""Room state transitions without an external database."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from app.core.errors import AppError
from app.core.security import hash_password
from app.models import BoardRoom, User
from app.services import board_games, board_rooms


@pytest.fixture(autouse=True)
def clean_db():
    yield


@pytest.fixture
def room_setup(monkeypatch):
    now = datetime(2026, 12, 9, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(board_rooms, "_now", lambda: now)
    users = [
        User(id=uuid.uuid4(), display_name=name)
        for name in ("Host", "Player", "Viewer", "Other")
    ]
    data = {
        "hostId": str(users[0].id),
        "members": [
            {"id": str(user.id), "name": user.display_name, "seenAt": now.isoformat()}
            for user in users
        ],
        "seats": [None, None],
        "state": None,
        "players": [],
        "messages": [],
        "vote": None,
        "banned": [],
        "revision": 0,
    }
    room = BoardRoom(
        id=uuid.uuid4(), game_type="chess", name="Room",
        password_hash=hash_password("secret"), data=data, updated_at=now,
    )
    db = AsyncMock()
    monkeypatch.setattr(board_rooms, "_locked", AsyncMock(return_value=room))
    return now, users, room, db


async def test_vote_requires_a_majority_and_target_cannot_vote(room_setup):
    _, users, room, db = room_setup
    host, target, viewer, other = users
    await board_rooms.room_action(db, room.id, host, "start_vote", {"targetId": str(target.id)})
    result = await board_rooms.room_action(db, room.id, host, "vote", {"approve": True})
    assert str(target.id) in [member["id"] for member in result["members"]]
    with pytest.raises(AppError) as error:
        await board_rooms.room_action(db, room.id, target, "vote", {"approve": True})
    assert error.value.status_code == 403
    result = await board_rooms.room_action(db, room.id, viewer, "vote", {"approve": True})
    assert str(target.id) not in [member["id"] for member in result["members"]]
    assert str(target.id) in room.data["banned"]
    assert result["vote"] is None
    with pytest.raises(AppError) as error:
        await board_rooms.join_room(db, room.id, "secret", target)
    assert error.value.status_code == 403


async def test_disconnected_player_forfeits_and_host_transfers(room_setup):
    now, users, room, db = room_setup
    host, player, viewer, other = users
    room.data["seats"] = [str(host.id), str(player.id)]
    room.data["players"] = [{"id": str(user.id), "name": user.display_name} for user in (host, player)]
    db.get.return_value = None
    room.data["state"] = board_games.create_game("chess")
    room.data["members"][0]["seenAt"] = (now - timedelta(seconds=121)).isoformat()
    result = await board_rooms.room_action(db, room.id, viewer, "heartbeat", {})
    assert result["state"]["winner"] == "black"
    assert result["state"]["terminal"] is True
    assert result["seats"] == [None, None]
    assert result["hostId"] == str(player.id)


async def test_room_requires_correct_password_and_hides_hash(room_setup):
    now, users, room, db = room_setup
    newcomer = User(id=uuid.uuid4(), display_name="New")
    with pytest.raises(AppError) as error:
        await board_rooms.join_room(db, room.id, "incorrect", newcomer)
    assert error.value.status_code == 403
    result = await board_rooms.join_room(db, room.id, "secret", newcomer)
    assert any(member["id"] == str(newcomer.id) for member in result["members"])
    assert "password_hash" not in result and "password" not in result


async def test_legacy_game_gets_deadline_when_next_accessed(room_setup):
    now, users, room, db = room_setup
    host, player = users[:2]
    room.data["seats"] = [str(host.id), str(player.id)]
    room.data["state"] = board_games.create_game("chess")
    result = await board_rooms.room_action(db, room.id, host, "heartbeat", {})
    assert datetime.fromisoformat(result["turnDeadline"]) == now + timedelta(seconds=90)
