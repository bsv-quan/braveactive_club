"""Persist AI comment-reply decisions and digest source URLs."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0026_ai_comment_replies"
down_revision = "0025_attendance_reminders"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ai_post_schedule_runs",
        sa.Column(
            "source_urls",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_table(
        "ai_comment_reply_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("comment_id", sa.Uuid(), nullable=True),
        sa.Column("post_id", sa.Uuid(), nullable=True),
        sa.Column("reply_comment_id", sa.Uuid(), nullable=True),
        sa.Column("commenter_id", sa.Uuid(), nullable=True),
        sa.Column("commenter_name", sa.String(length=40), nullable=False),
        sa.Column("post_content", sa.Text(), nullable=False),
        sa.Column("comment_content", sa.Text(), nullable=False),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("reply_content", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["comment_id"], ["post_comments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["post_id"], ["posts.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["reply_comment_id"], ["post_comments.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["commenter_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("comment_id"),
    )
    op.create_index(
        "ix_ai_comment_reply_logs_created_at_id",
        "ai_comment_reply_logs",
        ["created_at", "id"],
    )
    op.create_index(
        "ix_ai_comment_reply_logs_status_created_at",
        "ai_comment_reply_logs",
        ["status", "created_at"],
    )

def downgrade() -> None:
    op.drop_index("ix_ai_comment_reply_logs_status_created_at", table_name="ai_comment_reply_logs")
    op.drop_index("ix_ai_comment_reply_logs_created_at_id", table_name="ai_comment_reply_logs")
    op.drop_table("ai_comment_reply_logs")
    op.drop_column("ai_post_schedule_runs", "source_urls")
