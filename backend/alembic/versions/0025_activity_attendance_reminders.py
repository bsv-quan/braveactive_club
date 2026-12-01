"""Add per-occurrence attendance reminders."""

from alembic import op
import sqlalchemy as sa

revision = "0025_attendance_reminders"
down_revision = ("0023_slack_management", "0024_post_category")
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("activities", sa.Column("attendance_reminder_time", sa.Time(), nullable=True))
    op.add_column("activities", sa.Column("attendance_minimum_participants", sa.Integer(), nullable=True))
    op.add_column("activities", sa.Column("attendance_reminder_sent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activities", sa.Column("attendance_reminder_retry_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activities", sa.Column("attendance_followup_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("activities", sa.Column("attendance_followup_retry_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("activities", "attendance_followup_retry_at")
    op.drop_column("activities", "attendance_followup_checked_at")
    op.drop_column("activities", "attendance_reminder_retry_at")
    op.drop_column("activities", "attendance_reminder_sent_at")
    op.drop_column("activities", "attendance_minimum_participants")
    op.drop_column("activities", "attendance_reminder_time")
