"""Mark accounts migrated from password login as SSO-only."""

from alembic import op
import sqlalchemy as sa

revision = "0030_sso_only_accounts"
down_revision = "0029_sso_browser_binding"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("sso_only", sa.Boolean(), server_default=sa.false(), nullable=False),
    )


def downgrade() -> None:
    op.drop_column("users", "sso_only")
