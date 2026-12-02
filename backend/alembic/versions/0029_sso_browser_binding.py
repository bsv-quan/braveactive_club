"""Bind SSO transactions to browsers and move ERP IDs to their own table."""

from alembic import op
import sqlalchemy as sa

revision = "0029_sso_browser_binding"
down_revision = "0028_erp_oauth_sso"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "erp_staff_identities",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("staff_id", sa.String(length=160), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),
        sa.UniqueConstraint("staff_id"),
    )
    op.execute(
        sa.text(
            "INSERT INTO erp_staff_identities (id, user_id, staff_id) "
            "SELECT gen_random_uuid(), id, sso_subject FROM users WHERE sso_subject IS NOT NULL"
        )
    )
    op.drop_index("ix_users_sso_subject", table_name="users")
    op.drop_column("users", "sso_subject")

    op.execute(sa.text("DELETE FROM sso_authorizations"))
    op.add_column(
        "sso_authorizations",
        sa.Column("flow_cookie_hash", sa.String(length=64), nullable=False),
    )
    op.create_index(
        "ix_sso_authorizations_flow_cookie_hash",
        "sso_authorizations",
        ["flow_cookie_hash"],
    )


def downgrade() -> None:
    op.drop_index("ix_sso_authorizations_flow_cookie_hash", table_name="sso_authorizations")
    op.drop_column("sso_authorizations", "flow_cookie_hash")
    op.add_column("users", sa.Column("sso_subject", sa.String(length=160), nullable=True))
    op.create_index("ix_users_sso_subject", "users", ["sso_subject"], unique=True)
    op.execute(
        sa.text(
            "UPDATE users SET sso_subject = erp_staff_identities.staff_id "
            "FROM erp_staff_identities WHERE users.id = erp_staff_identities.user_id"
        )
    )
    op.drop_table("erp_staff_identities")
