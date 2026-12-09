"""Import every model so Alembic and ``Base.metadata`` see all tables."""

from app.models.club import (  # noqa: F401
    Activity,
    ActivityComment,
    ActivityParticipant,
    ActivityRecurrence,
    ActivityVote,
    Announcement,
    BadmintonRegistration,
)
from app.models.ai_schedule import AICommentReplyLog, AIPostScheduleRun  # noqa: F401
from app.models.slack_schedule import ActivitySlackDelivery, ActivitySlackSchedule  # noqa: F401
from app.models.game_score import GameDailyActivity, GameRound  # noqa: F401
from app.models.board_room import BoardRoom  # noqa: F401
from app.models.community import Feedback, Post, PostComment, PostCommentReaction, PostLike  # noqa: F401
from app.models.notification import Notification  # noqa: F401
from app.models.user import (  # noqa: F401
    AccountRequest,
    ErpStaffIdentity,
    EmailVerification,
    PendingSsoMigration,
    PasswordResetToken,
    SsoAuthorization,
    User,
    UserSession,
)
