"""Associate new activity comments with their authors."""

from alembic import op
import sqlalchemy as sa

revision = "0032_activity_comment_author_id"
down_revision = "0031_pending_sso_migrations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("activity_comments", sa.Column("author_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_activity_comments_author_id_users",
        "activity_comments",
        "users",
        ["author_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint("fk_activity_comments_author_id_users", "activity_comments", type_="foreignkey")
    op.drop_column("activity_comments", "author_id")
