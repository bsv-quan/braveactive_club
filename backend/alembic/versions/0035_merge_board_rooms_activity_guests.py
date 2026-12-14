"""Merge board room and activity guest migration branches."""

revision = "0035_merge_rooms_guests"
down_revision = ("0033_board_rooms", "0034_activity_guests")
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
