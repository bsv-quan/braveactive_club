import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from tests.conftest import register
from app.core.security import hash_password
from app.db.session import SessionFactory
from app.models import Activity, ActivityComment, ActivityParticipant, User
from app.services import activities as activities_service
from app.services import activity_location_migration

ACTIVITY = {
    "title": "Cầu lông tối thứ Ba",
    "description": "Giao lưu cầu lông cho mọi trình độ",
    "category": "CẦU LÔNG",
    "scheduleType": "scheduled",
    "day": "2026-11-03",
    "date": "2026-11-03T12:00:00.000Z",
    "creator": "An",
}


@pytest.fixture(autouse=True)
def mock_activity_location_detection(monkeypatch):
    async def no_location(_title, _description):
        return None

    monkeypatch.setattr(activities_service, "detect_activity_location", no_location)


async def login_as_admin(client):
    async with SessionFactory() as db:
        db.add(
            User(
                email="admin@bravesoft.com.vn",
                display_name="Admin",
                role="admin",
                password_hash=hash_password("AdminPass123"),
            )
        )
        await db.commit()
    login = await client.post(
        "/api/auth/login",
        json={"email": "admin@bravesoft.com.vn", "password": "AdminPass123"},
    )
    assert login.status_code == 200
    return {"X-CSRF-Token": login.json()["csrfToken"]}


async def test_all_activity_creation_requires_login(client):
    assert (await client.post("/api/activities", json=ACTIVITY)).status_code == 401
    quick = await client.post("/api/activities", json={"kind": "quick-signup", "title": "Chạy bộ", "day": "2026-11-04"})
    assert quick.status_code == 401
    legacy_signup = await client.post("/api/badminton", json={"date": "2026-11-04", "name": "Guest"})
    assert legacy_signup.status_code == 401
    legacy_cancel = await client.request("DELETE", "/api/badminton", json={"date": "2026-11-04", "name": "Guest"})
    assert legacy_cancel.status_code == 401


async def test_activity_lifecycle_and_duplicate(client):
    csrf = await register(client)
    created = await client.post("/api/activities", json=ACTIVITY, headers=csrf)
    assert created.status_code == 201
    activity_id = created.json()["activity"]["id"]
    assert created.json()["activity"]["approved"] is False
    assert (await client.get("/api/activities")).json()["activities"] == []
    assert (await client.get(f"/api/activities/{activity_id}")).status_code == 404
    assert (await client.post(f"/api/activities/{activity_id}/join", headers=csrf)).status_code == 404
    assert (await client.post("/api/activities", json=ACTIVITY, headers=csrf)).status_code == 409
    quick = await client.post(
        "/api/activities",
        json={"kind": "quick-signup", "title": "Chạy bộ", "day": "2026-11-04"},
        headers=csrf,
    )
    assert quick.status_code == 400

    session_cookie = client.cookies.get("ba_session")
    client.cookies.clear()
    assert (await client.post(f"/api/activities/{activity_id}/join")).status_code == 401
    assert (await client.post(f"/api/activities/{activity_id}/comments", json={"message": "Guest"})).status_code == 401
    assert (await client.post(f"/api/activities/{activity_id}/votes", json={"name": "Guest", "dates": ["2026-11-05"]})).status_code == 404
    assert (await client.request("DELETE", f"/api/activities/{activity_id}/join")).status_code == 401
    assert (await client.delete(f"/api/activities/{activity_id}")).status_code == 401
    admin_csrf = await login_as_admin(client)
    assert (await client.get("/api/admin/activities/pending")).status_code == 200
    approved = await client.post(f"/api/admin/activities/{activity_id}/approve", headers=admin_csrf)
    assert approved.status_code == 200, approved.text
    assert approved.json()["activity"]["approved"] is True
    client.cookies.set("ba_session", session_cookie)
    joined = await client.post(f"/api/activities/{activity_id}/join", json={"name": "Bình"}, headers=csrf)
    assert joined.status_code == 201 and joined.json()["name"] == "Alice"
    assert (await client.post(f"/api/activities/{activity_id}/join", json={"name": "Bình"}, headers=csrf)).status_code == 409
    comment = await client.post(
        f"/api/activities/{activity_id}/comments",
        json={"message": "Hẹn gặp", "authorName": "Bình"},
        headers=csrf,
    )
    assert comment.status_code == 201
    assert comment.json()["comment"]["authorName"] == "Alice"
    emoji_comment = await client.post(
        f"/api/activities/{activity_id}/comments",
        json={"message": "🙂"},
        headers=csrf,
    )
    assert emoji_comment.status_code == 201
    assert emoji_comment.json()["comment"]["message"] == "🙂"

    listed = (await client.get("/api/activities")).json()["activities"]
    scheduled = next(activity for activity in listed if activity["id"] == activity_id)
    assert scheduled["participants"] == ["Alice"]
    assert scheduled["comments"][0]["message"] == "Hẹn gặp"
    assert scheduled["comments"][0]["authorName"] == "Alice"
    assert scheduled["scheduleType"] == "scheduled" and scheduled["day"] == "2026-11-03"
    assert "votes" not in scheduled

    left = await client.request("DELETE", f"/api/activities/{activity_id}/join", json={"name": "Bình"}, headers=csrf)
    assert left.status_code == 200 and left.json()["name"] == "Alice"
    assert (await client.delete(f"/api/activities/{activity_id}", headers=csrf)).json()["deletedOccurrences"] == 1


async def test_guests_are_counted_per_registration_and_only_owner_can_edit(client):
    admin_csrf = await login_as_admin(client)
    created = await client.post("/api/activities", json=ACTIVITY, headers=admin_csrf)
    activity_id = created.json()["activity"]["id"]
    endpoint = f"/api/activities/{activity_id}/join"
    owner_csrf = await register(client, name="Member")
    owner_session = client.cookies.get("ba_session")
    for invalid in (-1, 6, 1.5, True):
        assert (await client.post(endpoint, json={"guestCount": invalid}, headers=owner_csrf)).status_code == 400
    assert (await client.post(endpoint, json={"guestCount": 2}, headers=owner_csrf)).status_code == 201
    detail = (await client.get(f"/api/activities/{activity_id}")).json()["activity"]
    assert detail["participants"] == ["Member"]
    assert detail["participantDetails"][0]["guestCount"] == 2
    assert detail["participantDetails"][0]["userId"] is not None
    other_csrf = await register(client, email="other@bravesoft.com.vn", name="Member")
    assert (await client.patch(endpoint, json={"guestCount": 4}, headers=other_csrf)).status_code == 404
    assert (await client.delete(endpoint, headers=other_csrf)).status_code == 404
    client.cookies.set("ba_session", owner_session)
    assert (await client.patch(endpoint, json={"guestCount": 5}, headers=owner_csrf)).status_code == 200
    assert (await client.patch(endpoint, json={"guestCount": 6}, headers=owner_csrf)).status_code == 400
    assert (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["participantDetails"][0]["guestCount"] == 5
    assert (await client.delete(endpoint, headers=owner_csrf)).status_code == 200
    assert (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["participantDetails"] == []


async def test_legacy_registration_must_rejoin_before_adding_guests(client):
    admin_csrf = await login_as_admin(client)
    created = await client.post("/api/activities", json=ACTIVITY, headers=admin_csrf)
    activity_id = created.json()["activity"]["id"]
    async with SessionFactory() as db:
        db.add(ActivityParticipant(activity_id=uuid.UUID(activity_id), name_key="member", name="Member"))
        await db.commit()
    csrf = await register(client, name="Member")
    endpoint = f"/api/activities/{activity_id}/join"
    assert (await client.patch(endpoint, json={"guestCount": 1}, headers=csrf)).status_code == 404
    assert (await client.delete(endpoint, headers=csrf)).status_code == 200
    assert (await client.post(endpoint, json={"guestCount": 1}, headers=csrf)).status_code == 201
    assert (await client.patch(endpoint, json={"guestCount": 2}, headers=csrf)).status_code == 200


async def test_guest_counts_are_independent_for_recurring_occurrences(client):
    csrf = await login_as_admin(client)
    created = await client.post(
        "/api/activities",
        json={**ACTIVITY, "repeat": {"interval": "weekly", "endType": "count", "count": 2}},
        headers=csrf,
    )
    assert created.status_code == 201
    activity_id = created.json()["activity"]["id"]
    occurrences = (await client.get(f"/api/activities/{activity_id}")).json()["occurrences"]
    assert len(occurrences) == 2
    first, second = [f"/api/activities/{item['id']}/join" for item in occurrences]
    assert (await client.post(first, json={"guestCount": 1}, headers=csrf)).status_code == 201
    assert (await client.post(second, json={"guestCount": 3}, headers=csrf)).status_code == 201
    assert (await client.patch(first, json={"guestCount": 5}, headers=csrf)).status_code == 200
    counts = [
        item["participantDetails"][0]["guestCount"]
        for item in (await client.get(f"/api/activities/{activity_id}")).json()["occurrences"]
    ]
    assert counts == [5, 3]
    assert (await client.delete(first, headers=csrf)).status_code == 200
    remaining = (await client.get(f"/api/activities/{activity_id}")).json()["occurrences"]
    assert remaining[0]["participantDetails"] == []
    assert remaining[1]["participantDetails"][0]["guestCount"] == 3


async def test_activity_comment_edit_delete_requires_verified_owner(client):
    admin_csrf = await login_as_admin(client)
    created = await client.post("/api/activities", json=ACTIVITY, headers=admin_csrf)
    activity_id = created.json()["activity"]["id"]
    admin_session = client.cookies.get("ba_session")
    owner_csrf = await register(client, name="Same Name")
    owner_session = client.cookies.get("ba_session")
    created_comment = await client.post(
        f"/api/activities/{activity_id}/comments", json={"message": "Hello"}, headers=owner_csrf
    )
    comment = created_comment.json()["comment"]
    assert comment["authorId"]
    comment_url = f"/api/activities/{activity_id}/comments/{comment['id']}"
    async with SessionFactory() as db:
        legacy = ActivityComment(activity_id=uuid.UUID(activity_id), author_name="Same Name", message="Old")
        db.add(legacy)
        await db.commit()
        legacy_id = legacy.id

    other_csrf = await register(client, email="other@bravesoft.com.vn", name="Same Name")
    assert (await client.patch(comment_url, json={"message": "Hijacked"}, headers=other_csrf)).status_code == 403
    assert (await client.delete(comment_url, headers=other_csrf)).status_code == 403
    client.cookies.set("ba_session", admin_session)
    assert (await client.delete(comment_url, headers=admin_csrf)).status_code == 403
    client.cookies.set("ba_session", owner_session)
    assert (await client.delete(f"/api/activities/{activity_id}/comments/{legacy_id}", headers=owner_csrf)).status_code == 403
    assert (await client.patch(comment_url, json={"message": "  "}, headers=owner_csrf)).status_code == 400
    assert (await client.patch(
        f"/api/activities/{uuid.uuid4()}/comments/{comment['id']}",
        json={"message": "Wrong activity"}, headers=owner_csrf,
    )).status_code == 404
    edited = await client.patch(comment_url, json={"message": " Updated "}, headers=owner_csrf)
    assert edited.status_code == 200
    assert edited.json()["comment"]["message"] == "Updated"
    assert (await client.delete(comment_url, headers=owner_csrf)).status_code == 200
    assert (await client.delete(comment_url, headers=owner_csrf)).status_code == 404
    comments = (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["comments"]
    assert [item["id"] for item in comments] == [str(legacy_id)]


async def test_admin_can_delete_all_activity_comments(client):
    admin_csrf = await login_as_admin(client)
    created = await client.post("/api/activities", json=ACTIVITY, headers=admin_csrf)
    activity_id = created.json()["activity"]["id"]
    admin_session = client.cookies.get("ba_session")
    approved = await client.post(
        f"/api/admin/activities/{activity_id}/approve", headers=admin_csrf
    )
    assert approved.status_code == 200

    member_csrf = await register(client, name="Member")
    comment = await client.post(
        f"/api/activities/{activity_id}/comments",
        json={"message": "Current comment"},
        headers=member_csrf,
    )
    assert comment.status_code == 201
    async with SessionFactory() as db:
        db.add(
            ActivityComment(
                activity_id=uuid.UUID(activity_id),
                author_name="Legacy author",
                message="Legacy comment",
            )
        )
        await db.commit()
    comments = (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["comments"]
    assert any(
        comment["authorName"] == "Legacy author" and comment["authorId"] is None
        for comment in comments
    )

    route = f"/api/admin/activities/{activity_id}/comments"
    assert (await client.delete(route)).status_code == 403
    client.cookies.clear()
    assert (await client.delete(route)).status_code == 401
    client.cookies.set("ba_session", admin_session)
    deleted = await client.delete(route, headers=admin_csrf)
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": 2}
    assert (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["comments"] == []
    assert (await client.delete(route, headers=admin_csrf)).json() == {"deleted": 0}
    assert (await client.delete(f"/api/admin/activities/{uuid.uuid4()}/comments", headers=admin_csrf)).status_code == 404


async def test_edit_activity_requires_owner_and_member_edit_is_reviewed(client, monkeypatch):
    member_csrf = await register(client, name="Organizer")
    created = await client.post(
        "/api/activities", json={**ACTIVITY, "shareToCommunity": True}, headers=member_csrf
    )
    activity_id = created.json()["activity"]["id"]
    member_session = client.cookies.get("ba_session")
    admin_csrf = await login_as_admin(client)
    approved = await client.post(f"/api/admin/activities/{activity_id}/approve", headers=admin_csrf)
    assert approved.status_code == 200
    assert approved.json()["communityPost"] is not None
    assert (await client.get(f"/api/activities/{activity_id}")).json()["canManage"] is True
    client.cookies.clear()
    assert (await client.get(f"/api/activities/{activity_id}")).json()["canManage"] is False
    client.cookies.set("ba_session", member_session)
    assert (await client.get(f"/api/activities/{activity_id}")).json()["canManage"] is True
    assert (await client.post(f"/api/activities/{activity_id}/join", headers=member_csrf)).status_code == 201

    other_csrf = await register(client, email="other@bravesoft.com.vn", name="Other")
    assert (await client.get(f"/api/activities/{activity_id}")).json()["canManage"] is False
    edit = {
        "title": "Cầu lông tại công viên",
        "description": "Gặp nhau tại công viên để chơi cầu lông.",
        "day": "2026-11-04",
        "date": "2026-11-04T12:00:00.000Z",
    }
    assert (await client.patch(f"/api/activities/{activity_id}", json=edit, headers=other_csrf)).status_code == 403
    client.cookies.clear()
    client.cookies.set("ba_session", member_session)

    calls = []

    async def detect_location(title, description):
        calls.append((title, description))
        return "Công viên"

    monkeypatch.setattr(activities_service, "detect_activity_location", detect_location)
    edited = await client.patch(f"/api/activities/{activity_id}", json=edit, headers=member_csrf)
    assert edited.status_code == 200, edited.text
    assert edited.json()["activity"]["approved"] is False
    assert edited.json()["activity"]["location"] == "Công viên"
    assert edited.json()["activity"]["participants"] == ["Organizer"]
    assert calls == [(edit["title"], edit["description"])]
    assert (await client.get(f"/api/activities/{activity_id}")).status_code == 404

    client.cookies.clear()
    admin_login = await client.post("/api/auth/login", json={"email": "admin@bravesoft.com.vn", "password": "AdminPass123"})
    admin_csrf = {"X-CSRF-Token": admin_login.json()["csrfToken"]}
    pending = await client.get("/api/admin/activities/pending")
    assert activity_id in [item["id"] for item in pending.json()["activities"]]
    reapproved = await client.post(f"/api/admin/activities/{activity_id}/approve", headers=admin_csrf)
    assert reapproved.status_code == 200, reapproved.text
    assert reapproved.json()["communityPost"] is None
    assert reapproved.json()["activity"]["participants"] == ["Organizer"]
    assert len((await client.get("/api/posts")).json()["posts"]) == 1


async def test_admin_edits_activity_without_approval_and_rejects_duplicate(client):
    csrf = await login_as_admin(client)
    first = await client.post("/api/activities", json=ACTIVITY, headers=csrf)
    other = await client.post(
        "/api/activities",
        json={**ACTIVITY, "title": "Hoạt động khác"},
        headers=csrf,
    )
    activity_id = first.json()["activity"]["id"]
    edit = {"title": "Tên mới", "description": "Nội dung mới cho hoạt động", "day": ACTIVITY["day"], "date": ACTIVITY["date"]}
    result = await client.patch(f"/api/activities/{activity_id}", json=edit, headers=csrf)
    assert result.status_code == 200, result.text
    assert result.json()["activity"]["approved"] is True
    duplicate = await client.patch(
        f"/api/activities/{activity_id}", json={**edit, "title": "Hoạt động khác"}, headers=csrf
    )
    assert duplicate.status_code == 409
    assert (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["title"] == "Tên mới"
    assert other.status_code == 201


async def test_edit_validation_and_repeating_series_guard(client):
    edit = {"title": "Tên hợp lệ", "description": "Nội dung hợp lệ", "day": ACTIVITY["day"], "date": ACTIVITY["date"]}
    assert (await client.patch(f"/api/activities/{uuid.uuid4()}", json=edit)).status_code == 401
    csrf = await login_as_admin(client)
    created = await client.post("/api/activities", json=ACTIVITY, headers=csrf)
    activity_id = created.json()["activity"]["id"]
    for invalid in (
        {**edit, "title": "x"},
        {**edit, "day": "invalid"},
        {**edit, "date": "invalid"},
        {**edit, "approved": True},
    ):
        response = await client.patch(f"/api/activities/{activity_id}", json=invalid, headers=csrf)
        assert response.status_code in (400, 422)
    assert (await client.get(f"/api/activities/{activity_id}")).json()["activity"]["title"] == ACTIVITY["title"]
    series = await client.post(
        "/api/activities",
        json={**ACTIVITY, "title": "Chuỗi định kỳ", "repeat": {"interval": "weekly", "endType": "count", "count": 2}},
        headers=csrf,
    )
    series_id = series.json()["activity"]["id"]
    response = await client.patch(f"/api/activities/{series_id}", json=edit, headers=csrf)
    assert response.status_code == 409
    assert len((await client.get(f"/api/activities/{series_id}")).json()["occurrences"]) == 2


async def test_activity_sharing_and_creator_use_account_name(client):
    csrf = await register(client, name="Organizer")
    shared = await client.post(
        "/api/activities",
        json={**ACTIVITY, "title": "Giao lưu tháng 11", "creator": "Someone else", "shareToCommunity": True},
        headers=csrf,
    )
    assert shared.status_code == 201, shared.text
    result = shared.json()
    assert result["activity"]["creator"] == "Organizer"
    assert result["activity"]["approved"] is False
    assert result["communityPost"] is None
    assert (await client.get("/api/posts")).json()["posts"] == []
    member_session = client.cookies.get("ba_session")
    admin_csrf = await login_as_admin(client)
    approved = await client.post(
        f"/api/admin/activities/{result['activity']['id']}/approve", headers=admin_csrf
    )
    assert approved.status_code == 200, approved.text
    result = approved.json()
    assert result["activity"]["approved"] is True
    client.cookies.set("ba_session", member_session)
    activity_url = result["communityPost"]["linkPreview"]["url"]
    assert activity_url.endswith(f"/activities/{result['activity']['id']}")
    assert result["communityPost"]["content"] == (
        "Hoạt động mới: Giao lưu tháng 11\n"
        "Nội dung:\n"
        f"{ACTIVITY['description']}\n\n"
        f"Loại hoạt động: {ACTIVITY['category']}\n"
        "Thời gian: 03/11/2026 19:00\n"
        f"Chi tiết và đăng ký:\n{activity_url}"
    )

    not_shared = await client.post(
        "/api/activities",
        json={**ACTIVITY, "title": "Không đăng lên cộng đồng"},
        headers=csrf,
    )
    assert not_shared.status_code == 201, not_shared.text
    assert not_shared.json()["communityPost"] is None
    posts = await client.get("/api/posts")
    assert [post["id"] for post in posts.json()["posts"]] == [result["communityPost"]["id"]]


async def test_activity_location_is_detected_once_and_reused_for_recurrences(client, monkeypatch):
    csrf = await register(client)
    detected = []

    async def detect_location(title, description):
        detected.append((title, description))
        return "Nhà văn hóa Thanh Niên, TP. Hồ Chí Minh"

    monkeypatch.setattr(activities_service, "detect_activity_location", detect_location)
    created = await client.post(
        "/api/activities",
        json={
            **ACTIVITY,
            "title": "Giao lưu cầu lông tại Nhà văn hóa Thanh Niên",
            "description": "Gặp nhau tại Nhà văn hóa Thanh Niên, TP. Hồ Chí Minh.",
            "repeat": {"interval": "weekly", "endType": "count", "count": 2},
        },
        headers=csrf,
    )
    assert created.status_code == 201, created.text
    activity_id = created.json()["activity"]["id"]
    assert created.json()["activity"]["location"] == "Nhà văn hóa Thanh Niên, TP. Hồ Chí Minh"
    assert len(detected) == 1

    admin_csrf = await login_as_admin(client)
    approved = await client.post(f"/api/admin/activities/{activity_id}/approve", headers=admin_csrf)
    assert approved.status_code == 200, approved.text

    activities = (await client.get("/api/activities")).json()["activities"]
    assert len(activities) == 2
    assert all(
        activity["location"] == "Nhà văn hóa Thanh Niên, TP. Hồ Chí Minh"
        for activity in activities
    )
    detail = await client.get(f"/api/activities/{activity_id}")
    assert detail.status_code == 200
    assert detail.json()["activity"]["location"] == "Nhà văn hóa Thanh Niên, TP. Hồ Chí Minh"
    assert len(detected) == 1


async def test_location_backfill_checks_series_once_and_marks_empty_results(monkeypatch):
    recurrence_id = uuid.uuid4()
    today = date.today()
    async with SessionFactory() as db:
        db.add_all(
            [
                Activity(
                    recurrence_series_id=recurrence_id,
                    title="Cầu lông hàng tuần",
                    title_key="cau long hang tuan",
                    description="Tập tại Nhà văn hóa Thanh Niên.",
                    category="CẦU LÔNG",
                    schedule_type="scheduled",
                    date=datetime.now(timezone.utc),
                    day=today - timedelta(days=2),
                    creator="Alice",
                ),
                Activity(
                    recurrence_series_id=recurrence_id,
                    title="Cầu lông hàng tuần",
                    title_key="cau long hang tuan",
                    description="Tập tại Nhà văn hóa Thanh Niên.",
                    category="CẦU LÔNG",
                    schedule_type="scheduled",
                    date=datetime.now(timezone.utc),
                    day=today - timedelta(days=1),
                    creator="Alice",
                ),
                Activity(
                    title="Chạy bộ",
                    title_key="chay bo",
                    description="Chạy bộ cuối tuần.",
                    category="THỂ THAO",
                    schedule_type="scheduled",
                    date=datetime.now(timezone.utc),
                    day=today,
                    creator="Alice",
                ),
            ]
        )
        await db.commit()

        calls = []

        async def detect_location(title, description):
            calls.append((title, description))
            return "Nhà văn hóa Thanh Niên" if "Cầu lông" in title else None

        monkeypatch.setattr(
            activity_location_migration,
            "detect_activity_location",
            detect_location,
        )
        processed, with_location = await activity_location_migration.backfill_activity_locations(db)

        assert (processed, with_location) == (3, 2)
        assert len(calls) == 2
        rows = list((await db.scalars(select(Activity).order_by(Activity.day))).all())
        assert [row.location for row in rows] == [
            "Nhà văn hóa Thanh Niên",
            "Nhà văn hóa Thanh Niên",
            None,
        ]
        assert all(row.location_checked_at is not None for row in rows)

        processed_again, with_location_again = (
            await activity_location_migration.backfill_activity_locations(db)
        )
        assert (processed_again, with_location_again) == (0, 0)
        assert len(calls) == 2


async def test_entertainment_activity_category_is_supported(client):
    csrf = await register(client)
    response = await client.post(
        "/api/activities",
        json={**ACTIVITY, "title": "Xem phim cuối tuần", "category": "GIẢI TRÍ"},
        headers=csrf,
    )

    assert response.status_code == 201, response.text
    assert response.json()["activity"]["category"] == "GIẢI TRÍ"
    assert response.json()["activity"]["approved"] is False


async def test_admin_can_list_and_delete_any_activity(client):
    member_csrf = await register(client, email="member@bravesoft.com.vn")
    created = await client.post(
        "/api/activities",
        json={**ACTIVITY, "repeat": {"interval": "weekly", "endType": "count", "count": 3}},
        headers=member_csrf,
    )
    activity_id = created.json()["activity"]["id"]
    assert created.json()["activity"]["approved"] is False
    assert (await client.get("/api/activities")).json()["activities"] == []
    assert (await client.get("/api/admin/activities")).status_code == 403
    admin_csrf = await login_as_admin(client)
    pending = await client.get("/api/admin/activities/pending")
    assert pending.status_code == 200
    assert [activity["id"] for activity in pending.json()["activities"]] == [activity_id]
    approval = await client.post(f"/api/admin/activities/{activity_id}/approve", headers=admin_csrf)
    assert approval.status_code == 200, approval.text
    assert approval.json()["generatedOccurrences"] == 2
    occurrence_ids = [
        activity["id"] for activity in (await client.get("/api/activities")).json()["activities"]
    ]
    assert len(occurrence_ids) == 3
    listed = await client.get("/api/admin/activities")
    assert listed.status_code == 200
    assert [activity["id"] for activity in listed.json()["activities"]] == [activity_id]
    for occurrence_id in occurrence_ids:
        detail = await client.get(f"/api/activities/{occurrence_id}")
        assert detail.status_code == 200
        assert detail.json()["activity"]["id"] == activity_id
        assert len(detail.json()["occurrences"]) == 3
    removed = await client.delete(f"/api/activities/{occurrence_ids[-1]}", headers=admin_csrf)
    assert removed.status_code == 200
    assert removed.json()["deletedOccurrences"] == 3
    assert (await client.get("/api/activities")).json()["activities"] == []
    direct = await client.post(
        "/api/activities",
        json={**ACTIVITY, "title": "Admin tạo trực tiếp", "day": "2026-11-04", "date": "2026-11-04T12:00:00.000Z"},
        headers=admin_csrf,
    )
    assert direct.status_code == 201, direct.text
    assert direct.json()["activity"]["approved"] is True
    assert direct.json()["generatedOccurrences"] == 0


async def test_date_polls_are_no_longer_supported(client):
    csrf = await register(client)
    poll = {**ACTIVITY, "scheduleType": "poll", "day": None, "date": None, "title": "Chọn ngày"}
    response = await client.post("/api/activities", json=poll, headers=csrf)
    assert response.status_code == 400
    quick_signup = await client.post("/api/activities", json={
        "kind": "quick-signup", "title": "Chạy bộ", "day": "2026-11-04",
    }, headers=csrf)
    assert quick_signup.status_code == 400


async def test_weekly_repeat_generates_occurrences(client):
    csrf = await register(client)
    body = {**ACTIVITY, "repeat": {"interval": "weekly", "endType": "count", "count": 4}}
    created = await client.post("/api/activities", json=body, headers=csrf)
    assert created.status_code == 201
    assert created.json()["generatedOccurrences"] == 0
    assert created.json()["activity"]["approved"] is False
    admin_csrf = await login_as_admin(client)
    approved = await client.post(
        f"/api/admin/activities/{created.json()['activity']['id']}/approve", headers=admin_csrf
    )
    assert approved.status_code == 200, approved.text
    assert approved.json()["generatedOccurrences"] == 3
    days = sorted(a["day"] for a in (await client.get("/api/activities")).json()["activities"])
    assert days == ["2026-11-03", "2026-11-10", "2026-11-17", "2026-11-24"]
    # Deleting one occurrence removes the entire series.
    first = (await client.get("/api/activities")).json()["activities"][0]["id"]
    assert (await client.delete(f"/api/activities/{first}", headers=admin_csrf)).json()["deletedOccurrences"] == 4


async def test_announcements_and_content(client):
    csrf = await register(client)
    body = {"title": "Giải đấu mới", "description": "Đăng ký tham gia nhé", "category": "CẦU LÔNG"}
    assert (await client.post("/api/announcements", json=body)).status_code == 403  # cookie without CSRF header
    assert (await client.post("/api/announcements", json=body, headers=csrf)).status_code == 403
    admin_csrf = await login_as_admin(client)
    created = await client.post("/api/announcements", json=body, headers=admin_csrf)
    assert created.status_code == 201
    content = (await client.get("/api/content")).json()
    assert [a["id"] for a in content["announcements"]][0] == "welcome"
    assert len(content["announcements"]) == 2 and len(content["posts"]) == 3

    ann_id = created.json()["announcement"]["id"]
    edited = await client.patch(f"/api/announcements/{ann_id}", json={**body, "title": "Giải đấu 2"}, headers=admin_csrf)
    assert edited.json()["announcement"]["title"] == "Giải đấu 2"
    assert (await client.delete(f"/api/announcements/{ann_id}", headers=admin_csrf)).status_code == 200


async def test_cron_requires_secret(client):
    assert (await client.get("/api/cron/activity-recurrences")).status_code == 401
    ok = await client.get("/api/cron/activity-recurrences", headers={"Authorization": "Bearer cron-test-secret"})
    assert ok.status_code == 200
