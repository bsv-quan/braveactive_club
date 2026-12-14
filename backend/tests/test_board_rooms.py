import uuid
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest
from starlette.websockets import WebSocketDisconnect
from sqlalchemy import select

from app.api.routes.board_rooms import room_socket
from app.core.rate_limit import limiter
from app.db.session import SessionFactory
from app.models import BoardRoom, GameDailyActivity, GameRound, User
from app.services import board_rooms
from app.services import board_games
from app.services.realtime import room_manager
from tests.conftest import register


async def member(client, email, name):
    client.cookies.clear()
    headers = await register(client, email=email, name=name)
    return client.cookies.get("ba_session"), headers


def use_member(client, member_info):
    session, headers = member_info
    client.cookies.clear()
    client.cookies.set("ba_session", session, domain="test.local", path="/")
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
    ready = await action(client, room_id, host, "start")
    assert ready.status_code == 200
    assert ready.json()["state"] is None
    assert len(ready.json()["ready"]) == 1
    assert (await action(client, room_id, guest, "start")).json()["state"]["terminal"] is False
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
    async with SessionFactory() as db:
        rows = (await db.execute(
            select(User.display_name, GameRound.score)
            .join(GameRound, GameRound.user_id == User.id)
            .order_by(User.display_name)
        )).all()
        assert rows == [("Guest", 0), ("Host", 100)]
        assert len((await db.scalars(select(GameDailyActivity).where(GameDailyActivity.attended.is_(True)))).all()) == 2
    assert (await action(client, room_id, guest, "surrender")).status_code == 403
    assert (await action(client, room_id, spectator, "seat", {"seat": 1})).status_code == 200


async def test_ready_resets_when_seat_changes_and_host_transfers(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    assert (await action(client, room_id, guest, "seat", {"seat": 1})).json()["ready"] == []
    assert (await action(client, room_id, host, "leave")).json() == {"left": True}
    room = (await action(client, room_id, guest, "heartbeat")).json()
    assert room["hostId"] == room["members"][0]["id"]
    assert (await action(client, room_id, guest, "leave")).json() == {"left": True}
    assert (await action(client, room_id, guest, "heartbeat")).status_code == 404


async def test_turn_deadline_resets_only_after_a_legal_move(client, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(board_rooms, "_now", lambda: now)
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    started = (await action(client, room_id, guest, "start")).json()
    assert datetime.fromisoformat(started["turnDeadline"]) == now + timedelta(seconds=90)
    assert datetime.fromisoformat(started["matchStartedAt"]) == now
    assert started["matchEndedAt"] is None

    now += timedelta(seconds=60)
    assert (await action(client, room_id, host, "move", {"move": {}})).status_code == 400
    unchanged = (await action(client, room_id, guest, "heartbeat")).json()
    assert unchanged["turnDeadline"] == started["turnDeadline"]
    assert unchanged["state"]["terminal"] is False
    now += timedelta(seconds=29)
    moved = (await action(client, room_id, host, "move", {"move": {"from": [6, 4], "to": [4, 4]}})).json()
    assert datetime.fromisoformat(moved["turnDeadline"]) == now + timedelta(seconds=90)
    assert moved["state"]["turn"] == "black"
    now += timedelta(seconds=89)
    assert (await action(client, room_id, guest, "heartbeat")).json()["state"]["terminal"] is False
    now += timedelta(seconds=1)
    timed_out = (await action(client, room_id, host, "heartbeat")).json()
    assert timed_out["state"]["winner"] == "white"
    assert timed_out["endReason"] == "timeout"
    assert datetime.fromisoformat(timed_out["matchEndedAt"]) == now


async def test_go_pass_starts_opponents_timer(client, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(board_rooms, "_now", lambda: now)
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "go", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    await action(client, room_id, guest, "start")
    now += timedelta(seconds=30)
    result = (await action(client, room_id, host, "move", {"move": {"pass": True}})).json()
    assert result["state"]["turn"] == "white"
    assert datetime.fromisoformat(result["turnDeadline"]) == now + timedelta(seconds=90)


async def test_active_rooms_require_auth_and_exclude_finished_games(client, monkeypatch):
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(board_rooms, "_now", lambda: now)
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Playing", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    assert (await client.get("/api/games/rooms/active", headers=use_member(client, guest))).json()["rooms"] == []
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    publish = AsyncMock()
    monkeypatch.setattr(board_rooms, "publish", publish)
    await action(client, room_id, guest, "start")
    publish.assert_awaited_once_with("room.activity")
    rooms = (await client.get("/api/games/rooms/active", headers=use_member(client, guest))).json()["rooms"]
    assert len(rooms) == 1
    assert rooms[0]["id"] == room_id
    assert rooms[0]["gameType"] == "chess"
    assert [player["name"] for player in rooms[0]["players"]] == ["Host", "Guest"]
    assert set(rooms[0]) == {"id", "name", "gameType", "players", "memberCount"}
    client.cookies.clear()
    assert (await client.get("/api/games/rooms/active")).status_code == 401
    now += timedelta(seconds=90)
    assert (await client.get("/api/games/rooms/active", headers=use_member(client, guest))).json()["rooms"] == []
    async with SessionFactory() as db:
        room = await db.get(BoardRoom, uuid.UUID(room_id))
        assert room.data["state"]["terminal"] is False
        assert (await db.scalars(select(GameRound))).all() == []
    await action(client, room_id, guest, "heartbeat")
    assert publish.await_count == 2


@pytest.mark.parametrize("trigger", ["move", "chat", "cleanup"])
async def test_turn_timeout_is_persisted_scored_and_broadcast(client, monkeypatch, trigger):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    await action(client, room_id, guest, "start")
    async with SessionFactory() as db:
        room = await db.get(BoardRoom, uuid.UUID(room_id))
        data = deepcopy(room.data)
        data["turnDeadline"] = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
        room.data = data
        await db.commit()

    publish = AsyncMock()
    monkeypatch.setattr(room_manager, "publish_room", publish)
    if trigger == "cleanup":
        async with SessionFactory() as db:
            await board_rooms.cleanup_rooms(db)
    else:
        response = await action(client, room_id, host, trigger, {
            "move": {"from": [6, 4], "to": [4, 4]},
        } if trigger == "move" else {"message": "Time's up"})
        assert response.status_code == (409 if trigger == "move" else 200)
        if trigger == "chat":
            assert response.json()["messages"][-1]["message"] == "Time's up"

    assert any(call.args[0]["endReason"] == "timeout" for call in publish.await_args_list)
    result = (await action(client, room_id, guest, "heartbeat")).json()
    assert result["state"]["winner"] == "black"
    assert result["endReason"] == "timeout"
    assert result["turnDeadline"] is None
    assert result["seats"] == [None, None]
    async with SessionFactory() as db:
        rows = (await db.execute(select(User.display_name, GameRound.score).join(GameRound).order_by(User.display_name))).all()
        assert rows == [("Guest", 100), ("Host", 0)]


@pytest.mark.parametrize("host_plays", [True, False])
async def test_force_close_scores_only_when_host_is_playing(client, host_plays):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    player = host
    if not host_plays:
        player = await member(client, "player@bravesoft.com.vn", "Player")
        await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, player), json={"password": "secret"})
    await action(client, room_id, player, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, player, "start")
    await action(client, room_id, guest, "start")
    assert (await action(client, room_id, host, "close")).json() == {"closed": True}
    async with SessionFactory() as db:
        rows = (await db.execute(select(User.display_name, GameRound.score).join(GameRound).order_by(User.display_name))).all()
        assert rows == ([("Guest", 100), ("Host", 0)] if host_plays else [])


async def test_draw_scores_both_players_without_counting_a_win(client, monkeypatch):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    await action(client, room_id, guest, "start")
    monkeypatch.setattr(board_games, "apply_room_move", lambda game, state, move: {
        **state, "terminal": True, "winner": None, "result": "draw",
    })
    assert (await action(client, room_id, host, "move", {"move": {}})).json()["state"]["result"] == "draw"
    await action(client, room_id, guest, "heartbeat")
    async with SessionFactory() as db:
        rows = (await db.scalars(select(GameRound))).all()
        assert sorted(row.score for row in rows) == [50, 50]
    achievements = (await client.get("/api/games/achievements", headers=use_member(client, host))).json()
    chess = next(item for item in achievements["me"]["perGame"] if item["gameType"] == "chess")
    assert chess["wins"] == 0
    assert chess["totalScore"] == 50


async def test_expired_player_forfeits_and_score_survives_room_close(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    await action(client, room_id, guest, "start")
    async with SessionFactory() as db:
        room = await db.get(BoardRoom, uuid.UUID(room_id))
        data = deepcopy(room.data)
        data["members"][0]["seenAt"] = (datetime.now(timezone.utc) - timedelta(seconds=121)).isoformat()
        room.data = data
        await db.commit()
    room = (await action(client, room_id, guest, "heartbeat")).json()
    assert room["state"]["winner"] == "black"
    assert room["hostId"] == room["members"][0]["id"]
    await action(client, room_id, guest, "close")
    async with SessionFactory() as db:
        rows = (await db.execute(select(User.display_name, GameRound.score).join(GameRound).order_by(User.display_name))).all()
        assert rows == [("Guest", 100), ("Host", 0)]


async def test_cleanup_scores_a_game_when_everyone_disconnects(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "chess", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    await action(client, room_id, guest, "start")
    async with SessionFactory() as db:
        room = await db.get(BoardRoom, uuid.UUID(room_id))
        data = deepcopy(room.data)
        now = datetime.now(timezone.utc)
        data["members"][0]["seenAt"] = (now - timedelta(seconds=130)).isoformat()
        data["members"][1]["seenAt"] = (now - timedelta(seconds=125)).isoformat()
        room.data = data
        room.updated_at = now - timedelta(seconds=125)
        await db.commit()
        await board_rooms.cleanup_rooms(db)
        assert await db.get(BoardRoom, uuid.UUID(room_id)) is None
        rows = (await db.execute(select(User.display_name, GameRound.score).join(GameRound).order_by(User.display_name))).all()
        assert rows == [("Guest", 100), ("Host", 0)]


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


class RoomSocket:
    def __init__(self, token=None):
        self.cookies = {"ba_session": token} if token else {}
        self.headers = {"origin": "http://localhost:3000"}
        self.events = []
        self.accepted = False
        self.closed = None

    async def accept(self):
        self.accepted = True

    async def send_json(self, event):
        self.events.append(deepcopy(event))

    async def close(self, code=1000):
        self.closed = code

    async def receive_text(self):
        raise WebSocketDisconnect()


async def test_room_socket_requires_membership_and_resyncs_after_reconnect(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room_id = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "caro", "name": "Room", "password": "secret"},
    )).json()["room"]["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"})
    viewer = await member(client, "viewer@bravesoft.com.vn", "Viewer")
    outsider = RoomSocket(viewer[0])
    await room_socket(outsider, uuid.UUID(room_id))
    assert not outsider.accepted and outsider.closed == 1008
    anonymous = RoomSocket()
    await room_socket(anonymous, uuid.UUID(room_id))
    assert not anonymous.accepted and anonymous.closed == 1008

    await client.post(f"/api/games/rooms/{room_id}/join", headers=use_member(client, viewer), json={"password": "secret"})
    first = RoomSocket(viewer[0])
    await room_socket(first, uuid.UUID(room_id))
    assert first.accepted and first.events[0]["room"]["state"] is None
    await action(client, room_id, host, "seat", {"seat": 0})
    await action(client, room_id, guest, "seat", {"seat": 1})
    await action(client, room_id, host, "start")
    await action(client, room_id, guest, "start")
    await action(client, room_id, host, "move", {"move": {"at": [7, 7]}})
    await action(client, room_id, guest, "chat", {"message": "Nice move"})
    second = RoomSocket(viewer[0])
    await room_socket(second, uuid.UUID(room_id))
    snapshot = second.events[0]["room"]
    assert snapshot["state"]["board"][7][7].lower() == "x"
    assert snapshot["messages"][-1]["message"] == "Nice move"
    assert snapshot["revision"] > first.events[0]["room"]["revision"]


async def test_room_socket_rate_limit_rejects_repeated_connections(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "caro", "name": "Room", "password": "secret"},
    )).json()["room"]
    for _ in range(60):
        assert limiter.hit(f"room-socket:{room['hostId']}", 60, 60) is None
    socket = RoomSocket(host[0])
    await room_socket(socket, uuid.UUID(room["id"]))
    assert not socket.accepted and socket.closed == 1013


async def test_room_updates_only_go_to_members_and_kicked_socket_is_closed(client):
    host = await member(client, "host@bravesoft.com.vn", "Host")
    room = (await client.post(
        "/api/games/rooms", headers=use_member(client, host),
        json={"gameType": "caro", "name": "Room", "password": "secret"},
    )).json()["room"]
    room_id = room["id"]
    guest = await member(client, "guest@bravesoft.com.vn", "Guest")
    joined = (await client.post(
        f"/api/games/rooms/{room_id}/join", headers=use_member(client, guest), json={"password": "secret"},
    )).json()["room"]
    host_id = room["hostId"]
    guest_id = next(item["id"] for item in joined["members"] if item["id"] != host_id)
    observer, other = RoomSocket(), RoomSocket()
    await room_manager.connect(observer, room_id, guest_id, "guest-session")
    await room_manager.connect(other, str(uuid.uuid4()), "other", "other-session")
    try:
        await action(client, room_id, host, "heartbeat")
        assert observer.events == []
        await action(client, room_id, host, "chat", {"message": "hello"})
        assert observer.events[-1]["room"]["messages"][-1]["message"] == "hello"
        assert other.events == []
        await action(client, room_id, host, "start_vote", {"targetId": guest_id})
        await action(client, room_id, host, "vote", {"approve": True})
        assert observer.events[-1] == {"type": "room.removed"}
        assert observer.closed == 1008
        count = len(observer.events)
        await action(client, room_id, host, "chat", {"message": "private"})
        assert len(observer.events) == count
    finally:
        room_manager.disconnect(observer)
        room_manager.disconnect(other)
