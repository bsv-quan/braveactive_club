"""Store multiplayer board rooms."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0033_board_rooms"
down_revision = "0032_activity_comment_author_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "board_rooms",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("game_type", sa.String(16), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_board_rooms_game_type", "board_rooms", ["game_type"])
    op.create_index("ix_board_rooms_updated_at", "board_rooms", ["updated_at"])


def downgrade() -> None:
    op.drop_index("ix_board_rooms_updated_at", table_name="board_rooms")
    op.drop_index("ix_board_rooms_game_type", table_name="board_rooms")
    op.drop_table("board_rooms")
