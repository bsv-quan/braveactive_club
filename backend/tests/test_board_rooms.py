import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.db.session import SessionFactory
from app.models import BoardRoom
from app.services import board_rooms
from tests.conftest import register


async def member(client, email, name):
    headers = await register(client, email=email, name=name)
    return client.cookies.get("ba_session"), headers


def use_member(client, member_info):
    session, headers = member_info
    client.cookies.set("ba_session", session)
    return headers


async def action(client, room_id, member_info, action_name, payload=None):
    return await client.post(
        f"/api/games/rooms/{room_id}/action",
        headers=use_member(client, member_info),
        json={"action": action_name, "payload": payload or {}},
    )


@pytest.mark.parametrize(
    ("game_type", "first", "second"),
    [
        ("chess", {"from": [6, 4], "to": [4, 4]}, {"from": [1, 4], "to": [3, 4]}),
        ("xiangqi", {"from": [6, 0], "to": [5, 0]}, {"from": [3, 0], "to": [4, 0]}),
        ("go", {"at": [4, 4]}, {"at": [4, 5]}),
        ("caro", {"at": [7, 7]}, {"at": [7, 8]}),
    ],
)
async def test_two_player_rounds_enforce_turns_and_seats(client, game_type, first, second):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    response = await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": game_type, "name": "Room", "password": "secret"},
    )
    assert response.status_code == 201
    room_id = response.json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    assert (await client.post(
        f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "wrong"},
    )).status_code == 403
    assert (await client.post(
        f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"},
    )).status_code == 200
    spectator = await member(client, "viewer@bravesoft.com.vn", "Viewer")
    assert (await client.post(
        f"/api/games/rooms/{room_id}/join", headers=use_member(client, spectator), json={"password": "secret"},
    )).status_code == 200
    assert (await action(client, room_id, host, "seat", {"seat": 0})).status_code == 200
    assert (await action(client, room_id, guest, "seat", {"seat": 0})).status_code == 409
    assert (await action(client, room_id, guest, "seat", {"seat": 1})).status_code == 200
    assert (await action(client, room_id, spectator, "start")).status_code == 409
    assert (await action(client, room_id, host, "start")).status_code == 200
    assert (await action(client, room_id, host, "seat", {"seat": 0})).status_code == 409
    assert (await action(client, room_id, host, "leave")).status_code == 409
    assert (await action(client, room_id, spectator, "move", {"move": first})).status_code == 403
    assert (await action(client, room_id, guest, "move", {"move": second})).status_code == 409
    assert (await action(client, room_id, host, "move", {"move": first})).status_code == 200
    assert (await action(client, room_id, guest, "move", {"move": second})).status_code == 200
    result = await action(client, room_id, guest, "surrender")
    assert result.status_code == 200
    assert result.json()["state"]["winner"] == board_rooms.SIDES[game_type][0]
    assert result.json()["seats"] == [None, None]
    assert (await action(client, room_id, spectator, "seat", {"seat": 1})).status_code == 200


async def test_room_vote_chat_close_and_expiration(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    response = await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )
    room_id = response.json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    joined = await client.post(
        f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"},
    )
    guest_id = next(item["id"] for item in joined.json()["room"]["members"] if item["name"] == "Guest")
    assert (await action(client, room_id, guest, "close")).status_code == 403
    assert (await action(client, room_id, guest, "start_vote", {"targetId": guest_id})).status_code == 403
    message = await action(client, room_id, guest, "chat", {"message": " Hello "})
    assert message.json()["messages"][0]["message"] == "Hello"
    assert (await action(client, room_id, host, "start_vote", {"targetId": guest_id})).status_code == 200
    assert (await action(client, room_id, guest, "vote", {"approve": True})).status_code == 403
    kicked = await action(client, room_id, host, "vote", {"approve": True})
    assert [item["name"] for item in kicked.json()["members"]] == ["Host"]
    assert (await client.post(
        f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"},
    )).status_code == 403
    assert (await action(client, room_id, host, "close")).json() == {"closed": True}

    response = await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "go", "name": "Expiry", "password": "secret"},
    )
    room_id = uuid.UUID(response.json()["room"]["id"])
    async with SessionFactory() as db:
        room = await db.scalar(select(BoardRoom).where(BoardRoom.id == room_id))
        room.updated_at = datetime.now(timezone.utc) - timedelta(seconds=121)
        await db.commit()
        await board_rooms.cleanup_rooms(db)
        assert await db.get(BoardRoom, room_id) is None
