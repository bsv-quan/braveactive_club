"""Slack delivery for activity notifications and Community post sharing."""

import calendar
import json
import logging
import uuid
from datetime import datetime, time, timedelta, timezone
from typing import Literal
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import can_manage
from app.db.session import SessionFactory
from app.models import Activity, ActivityRecurrence, ActivitySlackDelivery, ActivitySlackSchedule, Post, User
from app.schemas.club import AttendanceReminderInput, SlackScheduleInput
from app.services.activities import get_activity_or_404

logger = logging.getLogger("app.slack_notifications")
VIETNAM_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
RETRY_DELAY = timedelta(minutes=5)
BRAND_COLOR = "#0066FF"

_VI_WEEKDAYS = (
    "Thứ Hai",
    "Thứ Ba",
    "Thứ Tư",
    "Thứ Năm",
    "Thứ Sáu",
    "Thứ Bảy",
    "Chủ Nhật",
)

_ACTIVITY_CATEGORY_META: dict[str, tuple[str, str]] = {
    "badminton": ("🏸", "CẦU LÔNG"),
    "sport": ("⚽", "THỂ THAO"),
    "entertainment": ("🎉", "GIẢI TRÍ"),
    "charity": ("💚", "TỪ THIỆN"),
    "other": ("⚡", "HOẠT ĐỘNG CLB"),
}

_POST_CATEGORY_META: dict[str, tuple[str, str]] = {
    "culture": ("🎭", "Văn hoá"),
    "society": ("🏛️", "Xã hội"),
    "entertainment": ("🎬", "Giải trí"),
    "lifestyle": ("🌿", "Đời sống"),
    "sports": ("🏅", "Thể thao"),
    "technology": ("💻", "Công nghệ"),
}


def _escape_mrkdwn(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(text: str, limit: int) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return f"{cleaned[: max(1, limit - 1)].rstrip()}…"


def _quote_mrkdwn(text: str) -> str:
    lines = [line.strip() for line in text.strip().splitlines()]
    quoted = [f"> {_escape_mrkdwn(line)}" if line else ">" for line in lines]
    return "\n".join(quoted)


def _extract_post_headline(post: Post) -> str | None:
    if post.link_title and post.link_title.strip():
        return _truncate(post.link_title.strip(), 110)
    lines = [line.strip() for line in (post.content or "").splitlines() if line.strip()]
    if len(lines) >= 2 and len(lines[0]) <= 120:
        return _truncate(lines[0], 110)
    return None


def _valid_button_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _is_valid_slack_webhook(url: str) -> bool:
    parsed = urlparse(url)
    return (
        parsed.scheme == "https"
        and parsed.netloc == "hooks.slack.com"
        and parsed.path.startswith("/services/")
        and not parsed.query
        and not parsed.fragment
    )


def webhook_configured() -> bool:
    return _is_valid_slack_webhook(get_settings().slack_webhook_url)


def community_share_webhook_url(group: Literal["badminton", "all"]) -> str:
    settings = get_settings()
    if group == "badminton":
        webhook_url = settings.slack_webhook_url
    elif group == "all":
        webhook_url = settings.slack_all_webhook_url
    else:
        raise AppError("Kênh Slack không hợp lệ.", 422)
    if not _is_valid_slack_webhook(webhook_url):
        raise AppError("Webhook Slack chưa được cấu hình trên máy chủ.", 503)
    return webhook_url


def next_scheduled_at(schedule: ActivitySlackSchedule, after: datetime) -> datetime:
    """Find the next local slot, clamping monthly dates to the last day."""
    local_after = after.astimezone(VIETNAM_TZ)
    day = max(schedule.start_date, local_after.date())
    for offset in range(400):
        candidate_day = day + timedelta(days=offset)
        if schedule.interval == "weekly" and candidate_day.weekday() != schedule.weekday:
            continue
        if schedule.interval == "monthly" and candidate_day.day != min(
            schedule.month_day or 1, calendar.monthrange(candidate_day.year, candidate_day.month)[1]
        ):
            continue
        candidate = datetime.combine(candidate_day, schedule.send_time, tzinfo=VIETNAM_TZ)
        if candidate > local_after:
            return candidate.astimezone(timezone.utc)
    raise ValueError("Could not calculate next Slack notification")


async def managed_activity(db: AsyncSession, activity_id: uuid.UUID, user: User) -> Activity:
    activity = await get_activity_or_404(db, activity_id, include_pending=True)
    if not can_manage(user, activity.created_by):
        raise AppError("Bạn không có quyền quản lý thông báo hoạt động này.", 403)
    return activity


async def list_schedules(db: AsyncSession, activity_id: uuid.UUID, user: User) -> list[ActivitySlackSchedule]:
    await managed_activity(db, activity_id, user)
    return list((await db.scalars(
        select(ActivitySlackSchedule).where(ActivitySlackSchedule.activity_id == activity_id, ActivitySlackSchedule.cancelled.is_(False))
        .order_by(ActivitySlackSchedule.next_attempt_at, ActivitySlackSchedule.id)
    )).all())


async def create_schedule(db: AsyncSession, activity_id: uuid.UUID, user: User, body: SlackScheduleInput) -> ActivitySlackSchedule:
    activity = await managed_activity(db, activity_id, user)
    schedule = ActivitySlackSchedule(
        activity_id=activity_id,
        activity_title=activity.title,
        message=body.message.strip(),
        interval=body.interval,
        start_date=body.start_date,
        send_time=body.send_time,
        weekday=body.weekday,
        month_day=body.month_day,
    )
    schedule.next_attempt_at = next_scheduled_at(schedule, datetime.now(timezone.utc))
    db.add(schedule)
    await db.commit()
    await db.refresh(schedule)
    return schedule


async def get_attendance_reminder(
    db: AsyncSession, activity_id: uuid.UUID, user: User
) -> dict[str, object]:
    activity = await managed_activity(db, activity_id, user)
    if activity.recurrence_series_id:
        recurrence = await db.get(ActivityRecurrence, activity.recurrence_series_id)
        config = recurrence.template.get("attendanceReminder") if recurrence else None
        if config:
            return {
                "enabled": True,
                "reminder_time": time.fromisoformat(config["time"]),
                "minimum_participants": config["minimumParticipants"],
            }
    return {
        "enabled": activity.attendance_reminder_time is not None
        and activity.attendance_minimum_participants is not None,
        "reminder_time": activity.attendance_reminder_time,
        "minimum_participants": activity.attendance_minimum_participants,
    }


async def save_attendance_reminder(
    db: AsyncSession,
    activity_id: uuid.UUID,
    user: User,
    body: AttendanceReminderInput,
) -> dict[str, object]:
    activity = await managed_activity(db, activity_id, user)
    now = datetime.now(timezone.utc)
    local_now = now.astimezone(VIETNAM_TZ)
    recurrence = (
        await db.get(ActivityRecurrence, activity.recurrence_series_id)
        if activity.recurrence_series_id
        else None
    )
    if activity.recurrence_series_id:
        occurrences = await db.scalars(
            select(Activity)
            .where(Activity.recurrence_series_id == activity.recurrence_series_id)
            .with_for_update()
        )
        series_occurrences = list(occurrences.all())
        targets = (
            [
                occurrence
                for occurrence in series_occurrences
                if occurrence.day is not None and occurrence.day >= local_now.date()
            ]
            if body.enabled
            else series_occurrences
        )
    else:
        targets = [activity] if activity.day and activity.day >= local_now.date() else []

    if body.enabled:
        assert body.reminder_time is not None
        assert body.minimum_participants is not None
        if not targets:
            if not recurrence or activity.date is None:
                raise AppError("Hoạt động không còn ngày sắp tới để đặt thông báo.", 400)
            activity_start = activity.date.astimezone(VIETNAM_TZ).time().replace(tzinfo=None)
            if body.reminder_time >= activity_start:
                raise AppError("Giờ nhắc phải trước giờ bắt đầu hoạt động.", 400)
        for occurrence in targets:
            if occurrence.date is None:
                raise AppError("Hoạt động chưa có giờ bắt đầu để đặt thông báo.", 400)
            activity_start = occurrence.date.astimezone(VIETNAM_TZ).time().replace(tzinfo=None)
            if body.reminder_time >= activity_start:
                raise AppError("Giờ nhắc phải trước giờ bắt đầu hoạt động.", 400)
            if (
                occurrence.day == local_now.date()
                and body.reminder_time
                <= local_now.time().replace(tzinfo=None, second=0, microsecond=0)
            ):
                raise AppError(
                    "Giờ nhắc trong ngày hôm nay phải ở phía trước thời điểm hiện tại.",
                    400,
                )

    time_value = body.reminder_time if body.enabled else None
    minimum_value = body.minimum_participants if body.enabled else None
    if activity.recurrence_series_id:
        if recurrence:
            template = dict(recurrence.template)
            if body.enabled:
                template["attendanceReminder"] = {
                    "time": body.reminder_time.isoformat(timespec="minutes"),
                    "minimumParticipants": body.minimum_participants,
                }
            else:
                template.pop("attendanceReminder", None)
            recurrence.template = template

    for occurrence in targets:
        occurrence.attendance_reminder_time = time_value
        occurrence.attendance_minimum_participants = minimum_value
        if occurrence.attendance_reminder_sent_at is None:
            occurrence.attendance_reminder_retry_at = None
        if occurrence.attendance_followup_checked_at is None:
            occurrence.attendance_followup_retry_at = None

    await db.commit()
    return {
        "enabled": body.enabled,
        "reminder_time": time_value,
        "minimum_participants": minimum_value,
    }


async def delete_schedule(db: AsyncSession, activity_id: uuid.UUID, schedule_id: uuid.UUID, user: User) -> None:
    await managed_activity(db, activity_id, user)
    schedule = await db.scalar(
        select(ActivitySlackSchedule).where(
            ActivitySlackSchedule.id == schedule_id,
            ActivitySlackSchedule.activity_id == activity_id,
            ActivitySlackSchedule.cancelled.is_(False),
        ).with_for_update()
    )
    if schedule is None:
        raise AppError("Không tìm thấy lịch thông báo.", 404)
    schedule.cancelled = True
    schedule.paused = True
    await db.commit()


async def _send_webhook(
    text: str,
    *,
    attachments: list[dict] | None = None,
    webhook_url: str | None = None,
) -> None:
    payload: dict = {"text": text}
    if attachments:
        payload["attachments"] = attachments
    request = httpx.Request(
        "POST",
        webhook_url or get_settings().slack_webhook_url,
        content=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        extensions={"timeout": {"connect": 10, "read": 10, "write": 10, "pool": 10}},
    )
    async with httpx.AsyncHTTPTransport() as transport:
        response = await transport.handle_async_request(request)
        try:
            content = await response.aread()
            if response.status_code != 200 or content.strip() != b"ok":
                raise RuntimeError(f"Slack HTTP {response.status_code}")
        finally:
            await response.aclose()


def build_post_share_payload(
    text: str,
    *,
    post: Post | None = None,
    sharer_name: str | None = None,
    like_count: int = 0,
    comment_count: int = 0,
) -> tuple[str, list[dict] | None]:
    """Build a non-redundant Slack Block Kit card for a shared community post."""
    cleaned = text.strip()
    if post is None:
        return cleaned, None

    post_url = f"{get_settings().frontend_base_url.rstrip('/')}/community/posts/{post.id}"
    headline = _extract_post_headline(post)
    author_name = post.author.display_name if post.author else "Thành viên braveActive"
    sharer = sharer_name or author_name

    cat_emoji, cat_label = _POST_CATEGORY_META.get(post.category or "", ("", ""))
    cat_chip = f"  ·  {cat_emoji} *{_escape_mrkdwn(cat_label)}*" if cat_label else ""

    # Top-level `text` renders ONCE above the `#0066FF` card (not repeated inside blocks).
    top_text = f"📣 *{_escape_mrkdwn(sharer)}* vừa chia sẻ từ Cộng đồng braveActive{cat_chip}"

    engagement_parts: list[str] = []
    if like_count > 0:
        engagement_parts.append(f"❤️ *{like_count}* lượt thích")
    if comment_count > 0:
        engagement_parts.append(f"💬 *{comment_count}* bình luận")
    engagement_line = (
        "  ·  ".join(engagement_parts)
        if engagement_parts
        else "💬 Mở bài để thả tim & bình luận đầu tiên!"
    )

    source_suffix = f"  ·  🌐 {_escape_mrkdwn(_truncate(post.link_site, 40))}" if post.link_site else ""
    show_headline = bool(headline and headline.lower() not in cleaned.lower())
    card_title = headline if show_headline and headline else f"Bài viết từ {author_name}"
    title_link = (
        f"*<{post_url}|{_escape_mrkdwn(card_title)}>*"
        if _valid_button_url(post_url)
        else f"*{_escape_mrkdwn(card_title)}*"
    )
    byline = f"✍️ _{_escape_mrkdwn(author_name)}_{source_suffix}" if show_headline else (source_suffix.lstrip(" ·") if source_suffix else "")
    header_mrkdwn = f"{title_link}\n{byline}" if byline else title_link

    body_text = cleaned if len(cleaned) <= 2800 else f"{cleaned[:2799].rstrip()}…"

    blocks: list[dict] = [
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": header_mrkdwn,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": body_text,
            },
        },
    ]

    if _valid_button_url(post_url):
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "style": "primary",
                        "action_id": "open_community_post",
                        "text": {
                            "type": "plain_text",
                            "text": "👉 Đọc bài & thảo luận ngay",
                            "emoji": True,
                        },
                        "url": post_url,
                    }
                ],
            }
        )

    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": f"{engagement_line}  ·  ⚡ braveActive Community",
                }
            ],
        }
    )

    fallback_summary = f"{sharer} chia sẻ: {headline or cleaned} — {post_url}"
    attachments = [{"color": BRAND_COLOR, "fallback": _truncate(fallback_summary, 500), "blocks": blocks}]
    return top_text, attachments


async def send_post_share_message(
    text: str,
    *,
    group: Literal["badminton", "all"] = "badminton",
    post: Post | None = None,
    sharer_name: str | None = None,
    like_count: int = 0,
    comment_count: int = 0,
) -> None:
    """Send a composed post-share message to the selected community Slack group."""
    webhook_url = community_share_webhook_url(group)
    fallback, attachments = build_post_share_payload(
        text,
        post=post,
        sharer_name=sharer_name,
        like_count=like_count,
        comment_count=comment_count,
    )
    try:
        if attachments:
            if group == "badminton":
                await _send_webhook(fallback, attachments=attachments)
            else:
                await _send_webhook(fallback, attachments=attachments, webhook_url=webhook_url)
        else:
            if group == "badminton":
                await _send_webhook(fallback)
            else:
                await _send_webhook(fallback, webhook_url=webhook_url)
    except (httpx.HTTPError, RuntimeError) as error:
        logger.warning("Post Slack share failed: error_type=%s", type(error).__name__)
        raise AppError("Không thể gửi tin nhắn tới Slack. Vui lòng thử lại sau.", 502) from error


async def build_activity_slack_payload(
    db: AsyncSession,
    activity: Activity,
    message: str,
    now: datetime,
) -> tuple[str, str, list[dict]]:
    """Build a non-redundant Slack Block Kit reminder card + concise top lead + history summary."""
    displayed = activity
    no_upcoming = False
    if activity.recurrence_series_id:
        occurrence = await db.scalar(
            select(Activity).where(
                Activity.recurrence_series_id == activity.recurrence_series_id,
                Activity.approved.is_(True),
                Activity.day >= now.astimezone(VIETNAM_TZ).date(),
            ).order_by(Activity.day, Activity.id).limit(1)
        )
        if occurrence:
            displayed = occurrence
        else:
            no_upcoming = True

    if no_upcoming:
        when_human = "Chưa có lịch sắp tới"
    elif displayed.date:
        local_dt = displayed.date.astimezone(VIETNAM_TZ)
        weekday_name = _VI_WEEKDAYS[local_dt.weekday()]
        when_human = f"{weekday_name}, {local_dt.strftime('%d/%m/%Y')} · {local_dt.strftime('%H:%M')}"
    else:
        when_human = "Chưa chốt lịch"

    emoji, cat_label = _ACTIVITY_CATEGORY_META.get(displayed.category or "", ("⚡", "HOẠT ĐỘNG CLB"))
    participant_count = len(displayed.participants or [])
    if participant_count > 0:
        participants_text = f"*{participant_count} thành viên* đã giữ chỗ 🔥"
    else:
        participants_text = "Đang mở slot đầu tiên — rủ team ngay!"

    link = f"{get_settings().frontend_base_url.rstrip('/')}/activities/{activity.id}"
    header_title = _truncate(f"{emoji} {displayed.title}", 145)

    # Top-level `text` renders ONCE above the `#0066FF` card (not duplicated inside blocks).
    top_text = f"🔥 *ĐANG MỞ ĐĂNG KÝ*  ·  {emoji} *{cat_label}*  ·  braveActive Club"

    fields: list[dict] = [
        {"type": "mrkdwn", "text": f"*🗓️ Thời gian*\n{_escape_mrkdwn(when_human)}"},
        {"type": "mrkdwn", "text": f"*👥 Tham gia*\n{participants_text}"},
    ]
    if displayed.location and displayed.location.strip():
        fields.append(
            {
                "type": "mrkdwn",
                "text": f"*📍 Địa điểm*\n{_escape_mrkdwn(_truncate(displayed.location.strip(), 140))}",
            }
        )

    blocks: list[dict] = [
        {
            "type": "header",
            "text": {
                "type": "plain_text",
                "text": header_title,
                "emoji": True,
            },
        },
        {
            "type": "section",
            "text": {
                "type": "mrkdwn",
                "text": _quote_mrkdwn(_truncate(message, 1500)),
            },
        },
        {
            "type": "section",
            "fields": fields,
        },
    ]

    if _valid_button_url(link):
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "style": "primary",
                        "action_id": "open_activity_detail",
                        "text": {
                            "type": "plain_text",
                            "text": "🚀 Xem chi tiết & đăng ký ngay",
                            "emoji": True,
                        },
                        "url": link,
                    }
                ],
            }
        )

    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "mrkdwn",
                    "text": "⏰ Giờ Việt Nam (Asia/Ho_Chi_Minh)  ·  Bấm nút trên để giữ chỗ trong 3 giây",
                }
            ],
        }
    )

    location_line = f"\n📍 Địa điểm: {displayed.location.strip()}" if displayed.location and displayed.location.strip() else ""
    history_summary = (
        f"{emoji} [{cat_label}] {displayed.title}\n"
        f"💬 {message}\n"
        f"🗓️ Thời gian: {when_human} (Asia/Ho_Chi_Minh){location_line}\n"
        f"👥 Đã đăng ký: {participant_count} thành viên\n"
        f"🚀 Xem & đăng ký ngay: {link}"
    )
    attachments = [{"color": BRAND_COLOR, "fallback": _truncate(history_summary, 500), "blocks": blocks}]
    return history_summary, top_text, attachments


async def _message_for(db: AsyncSession, activity: Activity, message: str, now: datetime) -> str:
    history_summary, _, _ = await build_activity_slack_payload(db, activity, message, now)
    return history_summary


async def run_due_attendance_reminders(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Scheduler time must be timezone-aware")
    local_now = now.astimezone(VIETNAM_TZ)
    local_time = local_now.time().replace(tzinfo=None, second=0, microsecond=0)
    processed = 0
    for _ in range(100):
        async with SessionFactory() as db:
            activity = await db.scalar(
                select(Activity)
                .where(
                    Activity.approved.is_(True),
                    Activity.schedule_type == "scheduled",
                    Activity.attendance_minimum_participants.is_not(None),
                    or_(
                        and_(
                            Activity.day == local_now.date(),
                            Activity.attendance_reminder_time <= local_time,
                            Activity.attendance_reminder_sent_at.is_(None),
                            or_(
                                Activity.attendance_reminder_retry_at.is_(None),
                                Activity.attendance_reminder_retry_at <= now,
                            ),
                        ),
                        and_(
                            Activity.attendance_reminder_sent_at <= now - timedelta(hours=1),
                            Activity.attendance_followup_checked_at.is_(None),
                            or_(
                                Activity.attendance_followup_retry_at.is_(None),
                                Activity.attendance_followup_retry_at <= now,
                            ),
                        ),
                    ),
                )
                .order_by(Activity.day, Activity.attendance_reminder_time, Activity.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if activity is None:
                break

            if activity.attendance_reminder_sent_at is None:
                minimum = activity.attendance_minimum_participants
                assert minimum is not None
                message = (
                    "Đừng quên đăng kí nhé cả nhà!\n"
                    f"Cần tối thiểu {minimum} người tham gia, 1 tiếng sau nếu không đủ sẽ huỷ hoạt động đó."
                )
                if not webhook_configured():
                    activity.attendance_reminder_retry_at = now + RETRY_DELAY
                    logger.warning(
                        "Attendance reminder deferred: webhook_not_configured activity_id=%s",
                        activity.id,
                    )
                else:
                    try:
                        await _send_webhook(message)
                    except (httpx.HTTPError, RuntimeError) as error:
                        activity.attendance_reminder_retry_at = now + RETRY_DELAY
                        logger.warning(
                            "Attendance reminder delivery failed: activity_id=%s error_type=%s",
                            activity.id,
                            type(error).__name__,
                        )
                    else:
                        activity.attendance_reminder_sent_at = now
                        activity.attendance_reminder_retry_at = None
            else:
                minimum = activity.attendance_minimum_participants
                assert minimum is not None
                if len(activity.participants) >= minimum:
                    activity.attendance_followup_checked_at = now
                    activity.attendance_followup_retry_at = None
                elif not webhook_configured():
                    activity.attendance_followup_retry_at = now + RETRY_DELAY
                    logger.warning(
                        "Attendance follow-up deferred: webhook_not_configured activity_id=%s",
                        activity.id,
                    )
                else:
                    try:
                        await _send_webhook(
                            "Hoạt động không đủ người tham gia nên lần này off nhé! Hẹn mọi người hôm sau."
                        )
                    except (httpx.HTTPError, RuntimeError) as error:
                        activity.attendance_followup_retry_at = now + RETRY_DELAY
                        logger.warning(
                            "Attendance follow-up delivery failed: activity_id=%s error_type=%s",
                            activity.id,
                            type(error).__name__,
                        )
                    else:
                        activity.attendance_followup_checked_at = now
                        activity.attendance_followup_retry_at = None

            await db.commit()
            processed += 1
    return processed


async def run_due_slack_notifications(now: datetime | None = None) -> int:
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("Scheduler time must be timezone-aware")
    processed = 0
    for _ in range(50):
        async with SessionFactory() as db:
            schedule = await db.scalar(
                select(ActivitySlackSchedule)
                .where(
                    ActivitySlackSchedule.next_attempt_at <= now,
                    ActivitySlackSchedule.paused.is_(False),
                    ActivitySlackSchedule.cancelled.is_(False),
                    ActivitySlackSchedule.activity_id.is_not(None),
                )
                .order_by(ActivitySlackSchedule.next_attempt_at, ActivitySlackSchedule.id)
                .with_for_update(skip_locked=True)
                .limit(1)
            )
            if schedule is None:
                break
            activity = await db.get(Activity, schedule.activity_id, with_for_update=True)
            if activity is None:
                await db.rollback()
                continue
            if not activity.approved:
                schedule.next_attempt_at = next_scheduled_at(schedule, now)
                schedule.last_error = None
            elif not webhook_configured():
                schedule.next_attempt_at = now + RETRY_DELAY
                if schedule.last_error != "webhook_not_configured":
                    db.add(ActivitySlackDelivery(schedule_id=schedule.id, attempted_at=now, status="failed", error="webhook_not_configured"))
                schedule.last_error = "webhook_not_configured"
            else:
                history_summary, top_text, attachments = await build_activity_slack_payload(db, activity, schedule.message, now)
                try:
                    await _send_webhook(top_text, attachments=attachments)
                except (httpx.HTTPError, RuntimeError) as error:
                    schedule.next_attempt_at = now + RETRY_DELAY
                    schedule.last_error = "delivery_failed"
                    db.add(ActivitySlackDelivery(schedule_id=schedule.id, attempted_at=now, status="failed", message=history_summary, error="delivery_failed"))
                    logger.warning("Slack delivery failed: schedule_id=%s error_type=%s", schedule.id, type(error).__name__)
                else:
                    schedule.last_sent_at = now
                    schedule.last_error = None
                    schedule.next_attempt_at = next_scheduled_at(schedule, now)
                    db.add(ActivitySlackDelivery(schedule_id=schedule.id, attempted_at=now, status="sent", message=history_summary))
            await db.commit()
            processed += 1
    return processed + await run_due_attendance_reminders(now)
