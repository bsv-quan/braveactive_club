"""Add ERP OAuth identity and encrypted session-token storage."""

from alembic import op
import sqlalchemy as sa

revision = "0028_erp_oauth_sso"
down_revision = "0027_comment_threads"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("sso_subject", sa.String(length=160), nullable=True))
    op.create_index("ix_users_sso_subject", "users", ["sso_subject"], unique=True)

    op.add_column("user_sessions", sa.Column("sso_access_token", sa.String(length=8192), nullable=True))
    op.add_column("user_sessions", sa.Column("sso_refresh_token", sa.String(length=8192), nullable=True))
    op.add_column("user_sessions", sa.Column("sso_access_expires_at", sa.DateTime(timezone=True), nullable=True))

    op.create_table(
        "sso_authorizations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("code_verifier", sa.String(length=512), nullable=False),
        sa.Column("next_path", sa.String(length=2048), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sso_authorizations_state_hash", "sso_authorizations", ["state_hash"], unique=True)
    op.create_index("ix_sso_authorizations_expires_at", "sso_authorizations", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_sso_authorizations_expires_at", table_name="sso_authorizations")
    op.drop_index("ix_sso_authorizations_state_hash", table_name="sso_authorizations")
    op.drop_table("sso_authorizations")
    op.drop_column("user_sessions", "sso_access_expires_at")
    op.drop_column("user_sessions", "sso_refresh_token")
    op.drop_column("user_sessions", "sso_access_token")
    op.drop_index("ix_users_sso_subject", table_name="users")
    op.drop_column("users", "sso_subject")
