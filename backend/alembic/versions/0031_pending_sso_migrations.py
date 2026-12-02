"""Store short-lived SSO migrations until the user confirms."""

from alembic import op
import sqlalchemy as sa

revision = "0031_pending_sso_migrations"
down_revision = "0030_sso_only_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "pending_sso_migrations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("flow_cookie_hash", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("staff_id", sa.String(length=160), nullable=False),
        sa.Column("access_token", sa.String(length=8192), nullable=False),
        sa.Column("refresh_token", sa.String(length=8192), nullable=True),
        sa.Column("access_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_path", sa.String(length=2048), nullable=False),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("flow_cookie_hash"),
    )
    op.create_index(
        "ix_pending_sso_migrations_flow_cookie_hash",
        "pending_sso_migrations",
        ["flow_cookie_hash"],
    )
    op.create_index("ix_pending_sso_migrations_user_id", "pending_sso_migrations", ["user_id"])
    op.create_index("ix_pending_sso_migrations_expires_at", "pending_sso_migrations", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_pending_sso_migrations_expires_at", table_name="pending_sso_migrations")
    op.drop_index("ix_pending_sso_migrations_user_id", table_name="pending_sso_migrations")
    op.drop_index("ix_pending_sso_migrations_flow_cookie_hash", table_name="pending_sso_migrations")
    op.drop_table("pending_sso_migrations")
