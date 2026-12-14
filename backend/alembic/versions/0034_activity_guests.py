"""Store activity registration owners and accompanying guest counts."""

from alembic import op
import sqlalchemy as sa

revision = "0034_activity_guests"
down_revision = "0032_activity_comment_author_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("activity_participants", sa.Column("user_id", sa.Uuid(), nullable=True))
    op.add_column("activity_participants", sa.Column("guest_count", sa.Integer(), nullable=False, server_default="0"))
    op.create_foreign_key(
        "fk_activity_participants_user_id_users", "activity_participants", "users", ["user_id"], ["id"], ondelete="SET NULL"
    )
    op.create_check_constraint(
        "ck_activity_participants_guest_count", "activity_participants", "guest_count >= 0 AND guest_count <= 5"
    )
    op.create_index("uq_activity_participants_activity_user", "activity_participants", ["activity_id", "user_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_activity_participants_activity_user", table_name="activity_participants")
    op.drop_constraint("ck_activity_participants_guest_count", "activity_participants", type_="check")
    op.drop_constraint("fk_activity_participants_user_id_users", "activity_participants", type_="foreignkey")
    op.drop_column("activity_participants", "guest_count")
    op.drop_column("activity_participants", "user_id")
