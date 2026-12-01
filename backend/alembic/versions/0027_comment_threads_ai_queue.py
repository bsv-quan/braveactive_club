"""Add threaded comments, comment reactions and persistent AI reply queue."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0027_comment_threads"
down_revision = "0026_ai_comment_replies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "post_comments",
        sa.Column("parent_comment_id", sa.Uuid(), nullable=True),
    )
    op.create_foreign_key(
        "fk_post_comments_parent_comment_id",
        "post_comments",
        "post_comments",
        ["parent_comment_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_post_comments_post_parent_created",
        "post_comments",
        ["post_id", "parent_comment_id", "created_at"],
    )
    op.create_table(
        "post_comment_reactions",
        sa.Column("comment_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("reaction", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["comment_id"], ["post_comments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("comment_id", "user_id", "reaction"),
    )
    op.add_column(
        "ai_comment_reply_logs",
        sa.Column("attempt_count", sa.Integer(), server_default="0", nullable=False),
    )
    op.add_column(
        "ai_comment_reply_logs",
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "ai_comment_reply_logs",
        sa.Column(
            "source_urls",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_ai_comment_reply_logs_status_next_attempt",
        "ai_comment_reply_logs",
        ["status", "next_attempt_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_ai_comment_reply_logs_status_next_attempt", table_name="ai_comment_reply_logs")
    op.drop_column("ai_comment_reply_logs", "source_urls")
    op.drop_column("ai_comment_reply_logs", "next_attempt_at")
    op.drop_column("ai_comment_reply_logs", "attempt_count")
    op.drop_table("post_comment_reactions")
    op.drop_index("ix_post_comments_post_parent_created", table_name="post_comments")
    op.drop_constraint("fk_post_comments_parent_comment_id", "post_comments", type_="foreignkey")
    op.drop_column("post_comments", "parent_comment_id")
