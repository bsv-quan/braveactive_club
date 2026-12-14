"""Activity endpoints. Guests can browse activities; all changes require an account."""

import uuid

from fastapi import APIRouter, Depends

from app.api.deps import CurrentUser, DbSession, OptionalUser
from app.core.permissions import can_manage
from app.core.rate_limit import enforce_limit, rate_limit
from app.models import Activity
from app.schemas.club import (
    ActivityCreate,
    ActivityCreated,
    ActivityDetail,
    ActivityEdit,
    ActivityGuestUpdate,
    ActivityJoin,
    ActivityList,
    AttendanceReminderInput,
    AttendanceReminderOut,
    MessageBody,
    SlackScheduleInput,
    SlackScheduleOut,
)
from app.services import activities as service
from app.services import community, notifications, slack_notifications
from app.services.realtime import publish, publish_to_user

router = APIRouter(prefix="/activities", tags=["activities"])
activity_write_limit = Depends(rate_limit("activity-write", 60, 60))


@router.get("", response_model=ActivityList)
async def list_activities(db: DbSession):
    return ActivityList(activities=await service.list_activities(db))


@router.get("/{activity_id}", response_model=ActivityDetail)
async def get_activity_detail(activity_id: uuid.UUID, db: DbSession, user: OptionalUser):
    activity, occurrences = await service.get_activity_detail(db, activity_id)
    root = await db.get(Activity, activity.id)
    return ActivityDetail(
        activity=activity,
        occurrences=occurrences,
        can_manage=bool(user and root and can_manage(user, root.created_by)),
    )


@router.post("", response_model=ActivityCreated, status_code=201, dependencies=[activity_write_limit])
async def create_activity(body: ActivityCreate, db: DbSession, user: CurrentUser):
    """Create any activity type, requiring a fully authenticated account."""
    if body.share_to_community:
        enforce_limit(f"post:{user.id}", 20, 3600)
    activity, recurrence, generated, community_post_id = await service.create_activity(db, body, user)
    community_post = None
    if community_post_id:
        community_post = await community.get_post_out(db, community_post_id, user)
        recipients = await notifications.notify_post_created(db, user, community_post_id)
        for recipient_id, unread_count in recipients:
            await publish_to_user(str(recipient_id), "notification.created", unreadCount=unread_count)
        await publish("post.created", post=community_post.model_dump(mode="json", by_alias=True))
    elif not activity.approved:
        admin_recipients = await notifications.notify_admins_pending_activity(
            db, user, activity.title
        )
        for recipient_id, unread_count in admin_recipients:
            await publish_to_user(str(recipient_id), "notification.created", unreadCount=unread_count)
    return ActivityCreated(
        activity=service.to_activity_out(activity, {}),
        recurrence=recurrence,
        generated_occurrences=generated,
        community_post=community_post,
    )


@router.patch("/{activity_id}", dependencies=[activity_write_limit])
async def edit_activity(activity_id: uuid.UUID, body: ActivityEdit, db: DbSession, user: CurrentUser):
    activity = await service.edit_activity(db, activity_id, body, user)
    if not activity.approved:
        admin_recipients = await notifications.notify_admins_pending_activity(
            db, user, activity.title
        )
        for recipient_id, unread_count in admin_recipients:
            await publish_to_user(str(recipient_id), "notification.created", unreadCount=unread_count)
    return {"activity": service.to_activity_out(activity, {})}


@router.get("/{activity_id}/slack-schedules")
async def list_slack_schedules(activity_id: uuid.UUID, db: DbSession, user: CurrentUser):
    schedules = await slack_notifications.list_schedules(db, activity_id, user)
    return {"schedules": [SlackScheduleOut.model_validate(item) for item in schedules], "configured": slack_notifications.webhook_configured()}


@router.post("/{activity_id}/slack-schedules", status_code=201, dependencies=[activity_write_limit])
async def create_slack_schedule(activity_id: uuid.UUID, body: SlackScheduleInput, db: DbSession, user: CurrentUser):
    schedule = await slack_notifications.create_schedule(db, activity_id, user, body)
    return {"schedule": SlackScheduleOut.model_validate(schedule)}


@router.get("/{activity_id}/attendance-reminder", response_model=AttendanceReminderOut)
async def get_attendance_reminder(activity_id: uuid.UUID, db: DbSession, user: CurrentUser):
    settings = await slack_notifications.get_attendance_reminder(db, activity_id, user)
    return AttendanceReminderOut(**settings)


@router.put("/{activity_id}/attendance-reminder", response_model=AttendanceReminderOut, dependencies=[activity_write_limit])
async def save_attendance_reminder(
    activity_id: uuid.UUID,
    body: AttendanceReminderInput,
    db: DbSession,
    user: CurrentUser,
):
    settings = await slack_notifications.save_attendance_reminder(db, activity_id, user, body)
    return AttendanceReminderOut(**settings)


@router.delete("/{activity_id}/slack-schedules/{schedule_id}", dependencies=[activity_write_limit])
async def delete_slack_schedule(activity_id: uuid.UUID, schedule_id: uuid.UUID, db: DbSession, user: CurrentUser):
    await slack_notifications.delete_schedule(db, activity_id, schedule_id, user)
    return {"deleted": True}


@router.delete("/{activity_id}")
async def delete_activity(activity_id: uuid.UUID, db: DbSession, user: CurrentUser):
    removed = await service.delete_activity(db, user, activity_id)
    return {"deleted": True, "deletedOccurrences": removed}


@router.post("/{activity_id}/join", status_code=201, dependencies=[activity_write_limit])
async def join(activity_id: uuid.UUID, db: DbSession, user: CurrentUser, body: ActivityJoin | None = None):
    """Register the signed-in account using its profile display name."""
    return {"name": await service.join_activity(db, activity_id, user, body.guest_count if body else 0)}


@router.patch("/{activity_id}/join", dependencies=[activity_write_limit])
async def update_guests(activity_id: uuid.UUID, body: ActivityGuestUpdate, db: DbSession, user: CurrentUser):
    await service.update_activity_guests(db, activity_id, user, body.guest_count)
    return {"guestCount": body.guest_count}


@router.delete("/{activity_id}/join", dependencies=[activity_write_limit])
async def leave(activity_id: uuid.UUID, db: DbSession, user: CurrentUser):
    """Remove the signed-in account from an activity."""
    return {"name": await service.leave_activity(db, activity_id, user), "deleted": True}


@router.post("/{activity_id}/comments", status_code=201, dependencies=[activity_write_limit])
async def comment(activity_id: uuid.UUID, body: MessageBody, db: DbSession, user: CurrentUser):
    """Add a comment attributed to the signed-in account."""
    return {"comment": await service.add_activity_comment(db, activity_id, body.message, user)}


@router.patch("/{activity_id}/comments/{comment_id}", dependencies=[activity_write_limit])
async def edit_comment(activity_id: uuid.UUID, comment_id: uuid.UUID, body: MessageBody, db: DbSession, user: CurrentUser):
    return {"comment": await service.edit_activity_comment(db, activity_id, comment_id, body.message, user)}


@router.delete("/{activity_id}/comments/{comment_id}", dependencies=[activity_write_limit])
async def delete_comment(activity_id: uuid.UUID, comment_id: uuid.UUID, db: DbSession, user: CurrentUser):
    await service.delete_activity_comment(db, activity_id, comment_id, user)
    return {"deleted": True}
