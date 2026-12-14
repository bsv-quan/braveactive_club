"""FastAPI application factory."""

import asyncio
import contextlib
import logging
import os
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app.api.routes import activities, admin, auth, badminton, board_rooms, community, content, cron
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging_config import configure_logging
from app.core.middleware import BodySizeLimitMiddleware, OriginCheckMiddleware, SecurityHeadersMiddleware
from app.db.session import SessionFactory
from app.services.activities import run_recurrence_job
from app.services.ai_post_scheduler import run_due_ai_post_slots
from app.services.ai_content import run_due_ai_comment_replies
from app.services.post_category_migration import backfill_post_categories
from app.services.slack_notifications import run_due_slack_notifications
from app.services.board_rooms import cleanup_rooms

logger = logging.getLogger("app")
RECURRENCE_INTERVAL_SECONDS = 6 * 3600
AI_POST_SCHEDULE_INTERVAL_SECONDS = 30
SLACK_SCHEDULE_INTERVAL_SECONDS = 30
AI_COMMENT_REPLY_INTERVAL_SECONDS = 5


async def _recurrence_loop() -> None:
    """Periodically materialise upcoming occurrences of repeating activities."""
    while True:
        try:
            async with SessionFactory() as db:
                result = await run_recurrence_job(db)
            logger.info("Recurrence job: %s", result)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Recurrence job failed")
        await asyncio.sleep(RECURRENCE_INTERVAL_SECONDS)


async def _ai_post_schedule_loop() -> None:
    """Run scheduled AI posts shortly after their configured Vietnam-time slots."""
    logger.info("AI post scheduler started: timezone=Asia/Ho_Chi_Minh")
    while True:
        try:
            await run_due_ai_post_slots()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("AI post scheduler tick failed")
        await asyncio.sleep(AI_POST_SCHEDULE_INTERVAL_SECONDS)


async def _slack_schedule_loop() -> None:
    while True:
        try:
            await run_due_slack_notifications()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Slack notification scheduler tick failed")
        await asyncio.sleep(SLACK_SCHEDULE_INTERVAL_SECONDS)


async def _ai_comment_reply_loop() -> None:
    logger.info("AI comment reply worker started")
    while True:
        try:
            await run_due_ai_comment_replies()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("AI comment reply worker tick failed")
        await asyncio.sleep(AI_COMMENT_REPLY_INTERVAL_SECONDS)


async def _board_room_cleanup_loop() -> None:
    while True:
        try:
            async with SessionFactory() as db:
                await cleanup_rooms(db)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("Board room cleanup failed")
        await asyncio.sleep(30)


async def _post_category_backfill_once() -> None:
    """Scan uncategorized or unchecked posts on startup using AI (with safe fallback)."""
    try:
        async with SessionFactory() as db:
            processed, categorized = await backfill_post_categories(db, allow_fallback=True)
        if processed:
            logger.info("Post category backfill: processed=%s categorized=%s", processed, categorized)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001
        logger.exception("Post category startup backfill failed")


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    settings.validate_for_runtime()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    tasks = [
        asyncio.create_task(_recurrence_loop()),
        asyncio.create_task(_ai_post_schedule_loop()),
        asyncio.create_task(_slack_schedule_loop()),
        asyncio.create_task(_ai_comment_reply_loop()),
        asyncio.create_task(_board_room_cleanup_loop()),
    ]
    if "PYTEST_CURRENT_TEST" not in os.environ:
        tasks.append(asyncio.create_task(_post_category_backfill_once()))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task


def create_app() -> FastAPI:
    configure_logging()
    settings = get_settings()
    app = FastAPI(
        title="braveActive API",
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    register_exception_handlers(app)

    # Order matters: the last middleware added is the outermost (CORS must see everything).
    app.add_middleware(BodySizeLimitMiddleware)
    app.add_middleware(OriginCheckMiddleware)
    # Compress JSON responses (images are already compressed and below the threshold rule).
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.frontend_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
        max_age=600,
    )

    api = APIRouter(prefix="/api")
    for module in (auth, admin, activities, content, badminton, board_rooms, community, cron):
        api.include_router(module.router)
    app.include_router(api)
    app.include_router(community.media_router)
    app.include_router(community.ws_router)
    app.include_router(board_rooms.ws_router)

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"status": "ok"}

    return app


app = create_app()
