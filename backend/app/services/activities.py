"""Activity business logic: validation, recurrence expansion, participation and comments."""

import calendar
import logging
import unicodedata
import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import delete, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import can_manage
from app.models import (
    Activity,
    ActivityComment,
    ActivityParticipant,
    ActivityRecurrence,
    ActivitySlackSchedule,
    Post,
    User,
)
from app.schemas.club import ActivityCommentOut, ActivityCreate, ActivityEdit, ActivityOut, ActivityParticipantOut
from app.services import ai_content
from app.services.ai_content import detect_activity_location

logger = logging.getLogger("app.activities")

CATEGORIES = ("CẦU LÔNG", "TỪ THIỆN", "THỂ THAO", "GIẢI TRÍ")
INTERVALS = ("daily", "weekly", "monthly")
END_TYPES = ("never", "count", "until")
HORIZON_DAYS = 90
MAX_OCCURRENCES_PER_RUN = 100
RECURRENCE_LOCK_ID = 727301  # arbitrary advisory-lock key for the recurrence job


# ----------------------------------------------------------------- helpers
def normalize_text(value: str) -> str:
    """NFC-normalise, trim and collapse whitespace."""
    return " ".join(unicodedata.normalize("NFC", value).split())


def name_key(name: str) -> str:
    """Case-insensitive identity for participants/voters (same rule as the old app)."""
    return normalize_text(name).lower()


def parse_day(value: object) -> date | None:
    """Parse a strict YYYY-MM-DD string, returning ``None`` when invalid."""
    if not isinstance(value, str) or len(value) != 10:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def parse_datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or len(value) < 11 or value[10] != "T":
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def next_activity_day(day: date, interval: str, anchor_day: int) -> date:
    """Next occurrence date; monthly repeats keep the original day-of-month when possible."""
    if interval == "daily":
        return day + timedelta(days=1)
    if interval == "weekly":
        return day + timedelta(days=7)
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return date(year, month, min(anchor_day, calendar.monthrange(year, month)[1]))


def is_complete(rec: ActivityRecurrence) -> bool:
    if rec.end_type == "count":
        return rec.occurrence_count >= (rec.count or 0)
    if rec.end_type == "until":
        return rec.until is not None and rec.next_day > rec.until
    return False


def repeat_config(rec: ActivityRecurrence) -> dict:
    config: dict = {"interval": rec.interval, "endType": rec.end_type}
    if rec.count is not None:
        config["count"] = rec.count
    if rec.until is not None:
        config["until"] = rec.until.isoformat()
    return config


def to_activity_out(activity: Activity, repeat_by_series: dict[uuid.UUID, dict]) -> ActivityOut:
    repeat = repeat_by_series.get(activity.recurrence_series_id) if activity.recurrence_series_id else None
    return ActivityOut(
        id=activity.id,
        approved=activity.approved,
        kind=activity.kind,
        recurrence_series_id=activity.recurrence_series_id,
        repeat=repeat or activity.repeat,
        title=activity.title,
        description=activity.description,
        location=activity.location,
        category=activity.category,
        schedule_type=activity.schedule_type,
        date=activity.date,
        day=activity.day,
        created_at=activity.created_at,
        creator=activity.creator,
        participants=[p.name for p in activity.participants],
        participant_details=[ActivityParticipantOut.model_validate(p) for p in activity.participants],
        comments=[ActivityCommentOut.model_validate(c) for c in activity.comments],
    )


async def get_activity_or_404(
    db: AsyncSession, activity_id: uuid.UUID, *, include_pending: bool = False
) -> Activity:
    activity = await db.get(Activity, activity_id)
    if not activity or (not activity.approved and not include_pending):
        raise AppError("Không tìm thấy hoạt động.", 404)
    return activity


def validate_person_name(raw: str, message: str = "Tên cần từ 2 đến 40 ký tự.") -> str:
    name = normalize_text(raw)
    if not 2 <= len(name) <= 40:
        raise AppError(message, 400)
    return name


# ----------------------------------------------------------------- queries
async def list_activities(db: AsyncSession) -> list[ActivityOut]:
    activities = (
        await db.scalars(
            select(Activity).where(Activity.approved.is_(True)).order_by(Activity.created_at.desc())
        )
    ).all()
    recurrences = (await db.scalars(select(ActivityRecurrence))).all()
    repeat_by_series = {rec.id: repeat_config(rec) for rec in recurrences}
    return [to_activity_out(activity, repeat_by_series) for activity in activities]


async def list_activity_page(db: AsyncSession, offset: int, limit: int) -> tuple[list[ActivityOut], bool]:
    occurrence = aliased(Activity)
    series_root_id = (
        select(occurrence.id)
        .where(occurrence.recurrence_series_id == Activity.recurrence_series_id)
        .order_by(occurrence.day.asc(), occurrence.id.asc())
        .limit(1)
        .correlate(Activity)
        .scalar_subquery()
    )
    rows = (
        await db.scalars(
            select(Activity)
            .where(
                Activity.recurrence_series_id.is_(None)
                | (Activity.id == series_root_id)
            )
            .where(Activity.approved.is_(True))
            .order_by(Activity.created_at.desc(), Activity.id)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    has_more = len(rows) > limit
    activities = rows[:limit]
    series_ids = {activity.recurrence_series_id for activity in activities if activity.recurrence_series_id}
    repeat_by_series = {}
    if series_ids:
        recurrences = (
            await db.scalars(select(ActivityRecurrence).where(ActivityRecurrence.id.in_(series_ids)))
        ).all()
        repeat_by_series = {rec.id: repeat_config(rec) for rec in recurrences}
    return [to_activity_out(activity, repeat_by_series) for activity in activities], has_more


async def list_pending_activity_page(
    db: AsyncSession, offset: int, limit: int
) -> tuple[list[ActivityOut], bool]:
    rows = (
        await db.scalars(
            select(Activity)
            .outerjoin(
                ActivityRecurrence,
                Activity.recurrence_series_id == ActivityRecurrence.id,
            )
            .where(Activity.approved.is_(False), ActivityRecurrence.id.is_(None))
            .order_by(Activity.created_at.desc(), Activity.id)
            .offset(offset)
            .limit(limit + 1)
        )
    ).all()
    has_more = len(rows) > limit
    return [to_activity_out(activity, {}) for activity in rows[:limit]], has_more


async def get_activity_detail(db: AsyncSession, activity_id: uuid.UUID) -> tuple[ActivityOut, list[ActivityOut]]:
    requested = await get_activity_or_404(db, activity_id)
    if not requested.recurrence_series_id:
        return to_activity_out(requested, {}), [to_activity_out(requested, {})]

    occurrences = (
        await db.scalars(
            select(Activity)
            .where(Activity.recurrence_series_id == requested.recurrence_series_id)
            .order_by(Activity.day.asc(), Activity.id.asc())
        )
    ).all()
    if not occurrences:
        raise AppError("Không tìm thấy hoạt động.", 404)

    root = occurrences[0]
    recurrence = await db.get(ActivityRecurrence, requested.recurrence_series_id)
    repeat_by_series = (
        {requested.recurrence_series_id: repeat_config(recurrence)}
        if recurrence
        else {}
    )
    return (
        to_activity_out(root, repeat_by_series),
        [to_activity_out(item, repeat_by_series) for item in occurrences],
    )


# ------------------------------------------------------------------ create
def _validate_repeat(raw: dict | None, day: date | None) -> dict | None:
    if raw is None:
        return None
    if raw.get("interval") not in INTERVALS or raw.get("endType") not in END_TYPES:
        raise AppError("Cấu hình lặp lại không hợp lệ.", 400)
    config: dict = {"interval": raw["interval"], "endType": raw["endType"]}
    if raw["endType"] == "count":
        count = raw.get("count")
        if not isinstance(count, int) or isinstance(count, bool) or not 2 <= count <= 100:
            raise AppError("Ngày kết thúc hoặc số lần lặp không hợp lệ.", 400)
        config["count"] = count
    if raw["endType"] == "until":
        until = parse_day(raw.get("until"))
        if until is None or day is None or until <= day:
            raise AppError("Ngày kết thúc hoặc số lần lặp không hợp lệ.", 400)
        config["until"] = until.isoformat()
    return config


async def _activate_activity(
    db: AsyncSession, activity: Activity
) -> tuple[dict | None, int, uuid.UUID | None]:
    """Create recurrence rows and the optional community post for an approved activity."""
    recurrence_out: dict | None = None
    generated = 0
    if activity.repeat and activity.day and activity.date and activity.recurrence_series_id:
        repeat = activity.repeat
        anchor = activity.day.day
        rec = ActivityRecurrence(
            id=activity.recurrence_series_id,
            interval=repeat["interval"],
            end_type=repeat["endType"],
            count=repeat.get("count"),
            until=parse_day(repeat.get("until")),
            next_day=next_activity_day(activity.day, repeat["interval"], anchor),
            occurrence_count=1,
            anchor_day=anchor,
            template={
                "kind": activity.kind,
                "title": activity.title,
                "description": activity.description,
                "location": activity.location,
                "locationCheckedAt": (
                    activity.location_checked_at.isoformat()
                    if activity.location_checked_at
                    else None
                ),
                "category": activity.category,
                "creator": activity.creator,
                "createdBy": str(activity.created_by) if activity.created_by else None,
                "time": activity.date.astimezone(timezone.utc).strftime("%H:%M:%S"),
                "repeat": repeat,
            },
        )
        horizon = activity.day + timedelta(days=HORIZON_DAYS)
        generated, _ = await expand_series(db, rec, horizon, MAX_OCCURRENCES_PER_RUN - 1)
        if not is_complete(rec):
            db.add(rec)
            recurrence_out = {"id": str(rec.id), **repeat_config(rec)}

    community_post_id = None
    if activity.share_to_community and activity.created_by:
        local_when = activity.date.astimezone(timezone(timedelta(hours=7))) if activity.date else None
        activity_url = f"{get_settings().frontend_base_url.rstrip('/')}/activities/{activity.id}"
        scheduled_time = f"{local_when:%d/%m/%Y %H:%M}" if local_when else ""
        post_content = (
            f"Hoạt động mới: {activity.title}\n"
            "Nội dung:\n"
            f"{activity.description}\n\n"
            f"Loại hoạt động: {activity.category}\n"
            f"Thời gian: {scheduled_time}\n"
            f"Chi tiết và đăng ký:\n{activity_url}"
        )
        detected_category, checked_at = await ai_content.classify_post_category(
            post_content,
            link_url=activity_url,
            link_title=activity.title,
            link_description=activity.description,
            link_site="braveActive",
            activity_category=activity.category,
        )
        post = Post(
            author_id=activity.created_by,
            content=post_content,
            category=detected_category,
            category_checked_at=checked_at,
            link_url=activity_url,
            link_title=activity.title,
            link_description=activity.description,
            link_site="braveActive",
        )
        db.add(post)
        await db.flush()
        community_post_id = post.id

    return recurrence_out, generated, community_post_id


async def create_activity(
    db: AsyncSession, body: ActivityCreate, user: User
) -> tuple[Activity, dict | None, int, uuid.UUID | None]:
    """Create admin activities immediately and queue member activities for approval."""
    if body.kind not in (None, "activity"):
        raise AppError("Loại đăng ký không hợp lệ.", 400)
    if (
        body.description is None
        or body.category is None
        or body.schedule_type != "scheduled"
    ):
        raise AppError("Vui lòng nhập nội dung, loại và lịch hoạt động.", 400)

    title = body.title.strip()
    description = body.description.strip()
    creator = normalize_text(user.display_name)
    category = body.category
    schedule_type = "scheduled"
    when = parse_datetime(body.date)
    day = parse_day(body.day) or (when.date() if when else None)

    invalid = (
        len(title) < 3
        or len(title) > 120
        or not 5 <= len(description) <= 1000
        or not 2 <= len(creator) <= 40
        or category not in CATEGORIES
        or when is None
        or day is None
    )
    if invalid:
        raise AppError("Thông tin hoạt động chưa hợp lệ. Vui lòng kiểm tra lại các trường.", 400)

    repeat = _validate_repeat(body.repeat, day) if body.repeat is not None else None

    series_id = uuid.uuid4() if repeat else None
    activity = Activity(
        kind="activity",
        recurrence_series_id=series_id,
        repeat=repeat,
        title=title,
        title_key=name_key(title),
        description=description,
        location=None,
        category=category,
        schedule_type=schedule_type,
        date=when,
        day=day,
        creator=creator,
        created_by=user.id,
        approved=user.role == "admin",
        share_to_community=body.share_to_community,
    )
    db.add(activity)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        raise AppError("Đã có hoạt động cùng tên trong ngày này.", 409) from None

    activity.location = await detect_activity_location(title, description)
    activity.location_checked_at = datetime.now(timezone.utc)

    if not activity.approved:
        await db.commit()
        await db.refresh(activity)
        return activity, None, 0, None

    recurrence_out, generated, community_post_id = await _activate_activity(db, activity)
    await db.commit()
    await db.refresh(activity)
    return activity, recurrence_out, generated, community_post_id


async def edit_activity(db: AsyncSession, activity_id: uuid.UUID, body: ActivityEdit, user: User) -> Activity:
    activity = await get_activity_or_404(db, activity_id, include_pending=True)
    if not can_manage(user, activity.created_by):
        raise AppError("Bạn không có quyền sửa hoạt động này.", 403)
    if activity.recurrence_series_id or activity.schedule_type != "scheduled":
        raise AppError("Chưa hỗ trợ sửa hoạt động lặp hoặc lịch cũ.", 409)
    if not activity.approved and not activity.edit_pending:
        raise AppError("Hoạt động đang chờ duyệt lần đầu không thể sửa.", 409)

    title = body.title.strip()
    description = body.description.strip()
    when = parse_datetime(body.date)
    day = parse_day(body.day)
    if not 3 <= len(title) <= 120 or not 5 <= len(description) <= 1000 or when is None or day is None:
        raise AppError("Thông tin hoạt động chưa hợp lệ. Vui lòng kiểm tra lại các trường.", 400)

    location = await detect_activity_location(title, description)
    await db.execute(
        update(ActivitySlackSchedule)
        .where(ActivitySlackSchedule.activity_id == activity.id)
        .values(activity_title=title)
    )
    schedule_changed = activity.date != when or activity.day != day
    activity.title = title
    activity.title_key = name_key(title)
    activity.description = description
    activity.date = when
    activity.day = day
    if schedule_changed:
        activity.attendance_reminder_sent_at = None
        activity.attendance_reminder_retry_at = None
        activity.attendance_followup_checked_at = None
        activity.attendance_followup_retry_at = None
    activity.location = location
    activity.location_checked_at = datetime.now(timezone.utc)
    activity.approved = user.role == "admin"
    activity.edit_pending = not activity.approved
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise AppError("Đã có hoạt động cùng tên trong ngày này.", 409) from None
    await db.refresh(activity)
    return activity


async def approve_activity(
    db: AsyncSession, activity_id: uuid.UUID
) -> tuple[Activity, dict | None, int, uuid.UUID | None]:
    """Approve a pending activity and materialize its recurrence and optional community post."""
    activity = await get_activity_or_404(db, activity_id, include_pending=True)
    if activity.approved:
        raise AppError("Hoạt động này đã được duyệt.", 409)
    activity.approved = True
    if activity.edit_pending:
        activity.edit_pending = False
        recurrence_out, generated, community_post_id = None, 0, None
    else:
        recurrence_out, generated, community_post_id = await _activate_activity(db, activity)
    await db.commit()
    await db.refresh(activity)
    return activity, recurrence_out, generated, community_post_id


async def expand_series(db: AsyncSession, rec: ActivityRecurrence, horizon: date, max_new: int) -> tuple[int, int]:
    """Create due occurrences up to ``horizon``; returns (created, skipped_duplicates).

    Shared by the create endpoint and the scheduled job so both behave identically.
    """
    created = skipped = processed = 0
    template = rec.template
    while not is_complete(rec) and rec.next_day <= horizon and processed < max_new:
        day = rec.next_day
        hour, minute, second = (int(part) for part in template.get("time", "12:00:00").split(":"))
        statement = (
            pg_insert(Activity)
            .values(
                id=uuid.uuid4(),
                kind=template.get("kind", "activity"),
                recurrence_series_id=rec.id,
                repeat=template.get("repeat"),
                title=template["title"],
                title_key=name_key(template["title"]),
                description=template["description"],
                location=template.get("location"),
                location_checked_at=(
                    datetime.fromisoformat(template["locationCheckedAt"])
                    if template.get("locationCheckedAt")
                    else None
                ),
                category=template["category"],
                schedule_type="scheduled",
                date=datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=timezone.utc),
                day=day,
                attendance_reminder_time=(
                    time.fromisoformat(template["attendanceReminder"]["time"])
                    if template.get("attendanceReminder")
                    else None
                ),
                attendance_minimum_participants=(
                    template["attendanceReminder"]["minimumParticipants"]
                    if template.get("attendanceReminder")
                    else None
                ),
                creator=template["creator"],
                created_by=uuid.UUID(template["createdBy"]) if template.get("createdBy") else None,
            )
            .on_conflict_do_nothing(index_elements=["day", "title_key"], index_where=text("day IS NOT NULL"))
            .returning(Activity.id)
        )
        if await db.scalar(statement):
            created += 1
        else:
            skipped += 1
            logger.warning("Skipped repeat '%s' on %s: duplicate", template["title"], day)
        processed += 1
        rec.occurrence_count += 1
        rec.next_day = next_activity_day(day, rec.interval, rec.anchor_day)
    return created, skipped


async def run_recurrence_job(db: AsyncSession) -> dict[str, int]:
    """Generate upcoming occurrences for every active series (safe to run on many workers)."""
    locked = await db.scalar(text("SELECT pg_try_advisory_xact_lock(:id)"), {"id": RECURRENCE_LOCK_ID})
    if not locked:
        return {"created": 0, "skippedDuplicates": 0, "completedSeries": 0, "skipped": 1}

    horizon = datetime.now(timezone.utc).date() + timedelta(days=HORIZON_DAYS)
    created = skipped = completed = 0
    for rec in (await db.scalars(select(ActivityRecurrence))).all():
        if not is_complete(rec):
            new, dup = await expand_series(db, rec, horizon, MAX_OCCURRENCES_PER_RUN)
            created += new
            skipped += dup
        if is_complete(rec):
            await db.delete(rec)
            completed += 1
    await db.commit()
    return {"created": created, "skippedDuplicates": skipped, "completedSeries": completed, "skipped": 0}


# ------------------------------------------------------------------ delete
async def delete_activity(db: AsyncSession, user: User, activity_id: uuid.UUID) -> int:
    """Delete an activity (or the whole repeating series). Returns number of removed rows."""
    activity = await get_activity_or_404(db, activity_id)
    if not can_manage(user, activity.created_by):
        raise AppError("Bạn không có quyền xóa hoạt động này.", 403)

    targets = [activity]
    if activity.recurrence_series_id:
        targets = list(
            (await db.scalars(select(Activity).where(Activity.recurrence_series_id == activity.recurrence_series_id))).all()
        )
        rec = await db.get(ActivityRecurrence, activity.recurrence_series_id)
        if rec:
            await db.delete(rec)
    for target in targets:
        await db.delete(target)
    await db.commit()
    return len(targets)


# ------------------------------------------------- participation and polls
async def join_activity(db: AsyncSession, activity_id: uuid.UUID, user: User, guest_count: int = 0) -> str:
    name = validate_person_name(user.display_name)
    await get_activity_or_404(db, activity_id)
    statement = (
        pg_insert(ActivityParticipant)
        .values(activity_id=activity_id, name_key=name_key(name), name=name, user_id=user.id, guest_count=guest_count)
        .on_conflict_do_nothing()
        .returning(ActivityParticipant.name_key)
    )
    if not await db.scalar(statement):
        raise AppError("Tên này đã tham gia hoạt động rồi.", 409)
    await db.commit()
    return name


async def update_activity_guests(db: AsyncSession, activity_id: uuid.UUID, user: User, guest_count: int) -> None:
    await get_activity_or_404(db, activity_id)
    participant = await db.scalar(
        select(ActivityParticipant).where(
            ActivityParticipant.activity_id == activity_id, ActivityParticipant.user_id == user.id
        )
    )
    if not participant:
        raise AppError("Không tìm thấy đăng ký đã xác minh. Vui lòng đăng ký lại.", 404)
    participant.guest_count = guest_count
    await db.commit()


async def leave_activity(db: AsyncSession, activity_id: uuid.UUID, user: User) -> str:
    name = validate_person_name(user.display_name, "Tên người tham gia không hợp lệ.")
    await get_activity_or_404(db, activity_id)
    participant = await db.scalar(
        select(ActivityParticipant).where(
            ActivityParticipant.activity_id == activity_id, ActivityParticipant.user_id == user.id
        )
    )
    if not participant:
        legacy = await db.get(ActivityParticipant, (activity_id, name_key(name)))
        participant = legacy if legacy and legacy.user_id is None else None
    if not participant:
        raise AppError("Không tìm thấy người tham gia cần xóa.", 404)
    await db.delete(participant)
    await db.commit()
    return participant.name


def validate_comment_message(raw_message: str) -> str:
    message = raw_message.strip()
    if not 1 <= len(message) <= 1000:
        raise AppError("Nội dung bình luận cần từ 1 đến 1000 ký tự.", 400)
    return message


async def add_activity_comment(
    db: AsyncSession, activity_id: uuid.UUID, raw_message: str, user: User
) -> ActivityCommentOut:
    message = validate_comment_message(raw_message)
    await get_activity_or_404(db, activity_id)
    comment = ActivityComment(
        activity_id=activity_id,
        author_id=user.id,
        author_name=validate_person_name(user.display_name),
        message=message,
    )
    db.add(comment)
    await db.commit()
    await db.refresh(comment)
    return ActivityCommentOut.model_validate(comment)


async def get_owned_activity_comment(
    db: AsyncSession, activity_id: uuid.UUID, comment_id: uuid.UUID, user: User
) -> ActivityComment:
    await get_activity_or_404(db, activity_id)
    comment = await db.get(ActivityComment, comment_id)
    if not comment or comment.activity_id != activity_id:
        raise AppError("Không tìm thấy bình luận.", 404)
    if comment.author_id != user.id:
        raise AppError("Bạn không có quyền sửa hoặc xóa bình luận này.", 403)
    return comment


async def edit_activity_comment(
    db: AsyncSession, activity_id: uuid.UUID, comment_id: uuid.UUID, raw_message: str, user: User
) -> ActivityCommentOut:
    comment = await get_owned_activity_comment(db, activity_id, comment_id, user)
    comment.message = validate_comment_message(raw_message)
    await db.commit()
    await db.refresh(comment)
    return ActivityCommentOut.model_validate(comment)


async def delete_activity_comment(
    db: AsyncSession, activity_id: uuid.UUID, comment_id: uuid.UUID, user: User
) -> None:
    comment = await get_owned_activity_comment(db, activity_id, comment_id, user)
    await db.delete(comment)
    await db.commit()


async def delete_activity_comments(db: AsyncSession, activity_id: uuid.UUID) -> int:
    if await db.get(Activity, activity_id) is None:
        raise AppError("Không tìm thấy hoạt động.", 404)
    result = await db.execute(
        delete(ActivityComment).where(ActivityComment.activity_id == activity_id)
    )
    await db.commit()
    return result.rowcount or 0
