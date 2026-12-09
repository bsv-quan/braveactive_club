from datetime import datetime
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from app.db.session import SessionFactory
from app.core.errors import AppError
from app.models import AIPostScheduleRun, Post, User
from app.services import ai_content, ai_post_scheduler

VIETNAM_TZ = ZoneInfo("Asia/Ho_Chi_Minh")


def technology_candidate():
    return ai_content.RSSCandidate(
        topic="technology",
        title="New AI technology research",
        url="https://techcrunch.com/2026/11/19/new-ai-research/",
        description="A recent report about artificial intelligence research.",
        published_at=datetime(2026, 11, 19, 5, 15, tzinfo=VIETNAM_TZ),
        source_domain="techcrunch.com",
    )


async def test_ai_scheduler_publishes_the_weighted_hourly_slot_once(monkeypatch):
    monkeypatch.setattr(
        ai_content,
        "_rss_candidates",
        AsyncMock(return_value=[technology_candidate()]),
    )
    monkeypatch.setattr(
        ai_content,
        "_generate_article",
        AsyncMock(
            return_value=ai_content.ArticleDraft(
                title="Nghiên cứu AI mới",
                content="Một báo cáo mới trình bày nghiên cứu về trí tuệ nhân tạo và các ứng dụng kỹ thuật liên quan. " * 2,
            )
        ),
    )
    now = datetime(2026, 11, 19, 17, 31, tzinfo=VIETNAM_TZ)
    slot = next(slot for slot in ai_post_scheduler.SCHEDULED_SLOTS if slot.key == "weighted-1700")
    content_slot = ai_post_scheduler._slot_content_for_date(slot, now.date())

    completed = await ai_post_scheduler.run_due_ai_post_slots(now)
    duplicate_run = await ai_post_scheduler.run_due_ai_post_slots(now)

    assert completed == 1
    assert duplicate_run == 0
    ai_content._rss_candidates.assert_awaited_once_with(
        content_slot.topics[0],
        4,
        now=now,
        topics=content_slot.topics,
        ai_technology_only=content_slot.ai_technology_only,
        cybersecurity_only=content_slot.cybersecurity_only,
    )
    async with SessionFactory() as db:
        run = await db.scalar(
            select(AIPostScheduleRun).where(
                AIPostScheduleRun.slot_date == now.date(),
                AIPostScheduleRun.slot_key == "weighted-1700",
            )
        )
        posts_count = await db.scalar(select(func.count()).select_from(Post))
        post = await db.scalar(select(Post))
        author = await db.scalar(select(User).where(User.id == post.author_id))

    assert run.status == "posted"
    assert run.post_id == post.id
    assert run.source_urls == [technology_candidate().url]
    assert posts_count == 1
    assert post.approved is False
    assert author.display_name == "braveActive AI"


async def test_ai_scheduler_publishes_when_ai_account_is_admin(monkeypatch):
    monkeypatch.setattr(ai_content, "_rss_candidates", AsyncMock(return_value=[technology_candidate()]))
    monkeypatch.setattr(
        ai_content,
        "_generate_article",
        AsyncMock(
            return_value=ai_content.ArticleDraft(
                title="Bài AI đã được tự động đăng",
                content="Nội dung bài đăng do tài khoản braveActive AI tạo và công khai trực tiếp. " * 2,
            )
        ),
    )
    async with SessionFactory() as db:
        ai_user = await ai_content._get_ai_user(db)
        ai_user.role = "admin"
        await db.commit()

    now = datetime(2026, 11, 23, 9, 31, tzinfo=VIETNAM_TZ)
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 1

    async with SessionFactory() as db:
        post = await db.scalar(select(Post))
        author = await db.scalar(select(User).where(User.id == post.author_id))

    assert post.approved is True
    assert post.hidden is False
    assert author.role == "admin"


async def test_ai_scheduler_holds_post_for_review_when_ai_account_is_member(monkeypatch):
    monkeypatch.setattr(ai_content, "_rss_candidates", AsyncMock(return_value=[technology_candidate()]))
    monkeypatch.setattr(
        ai_content,
        "_generate_article",
        AsyncMock(
            return_value=ai_content.ArticleDraft(
                title="Bài AI chờ duyệt",
                content="Bài này được giữ ở trạng thái chờ duyệt do tài khoản AI là thành viên. " * 2,
            )
        ),
    )
    async with SessionFactory() as db:
        ai_user = await ai_content._get_ai_user(db)
        ai_user.role = "user"
        await db.commit()

    now = datetime(2026, 11, 23, 9, 31, tzinfo=VIETNAM_TZ)
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 1

    async with SessionFactory() as db:
        post = await db.scalar(select(Post))

    assert post.approved is False


async def test_ai_scheduler_does_not_run_before_a_slot(monkeypatch):
    fetch = AsyncMock()
    monkeypatch.setattr(ai_content, "_rss_candidates", fetch)

    completed = await ai_post_scheduler.run_due_ai_post_slots(
        datetime(2026, 11, 19, 7, 59, tzinfo=VIETNAM_TZ)
    )

    assert completed == 0
    fetch.assert_not_awaited()


async def test_ai_technology_slot_uses_only_ai_feeds(monkeypatch):
    fetched_urls = []
    now = datetime(2026, 11, 19, 17, 31, tzinfo=VIETNAM_TZ)

    async def fetch(url, topic, requested_now):
        fetched_urls.append(url)
        return []

    monkeypatch.setattr(ai_content, "_fetch_feed", fetch)

    await ai_content._rss_candidates(
        "technology",
        4,
        now=now,
        topics=("technology",),
        ai_technology_only=True,
    )

    assert fetched_urls == list(ai_content.AI_TECH_FEEDS)


async def test_ai_scheduler_publishes_morning_digest_with_all_selected_sources(monkeypatch):
    source = technology_candidate()
    generate_digest = AsyncMock(
        return_value=(
            ai_content.NewsDigestPostDraft(
                title="Bản tin sáng 19/11/2026",
                content="Tổng hợp các tin công nghệ mới trong đêm qua. " * 4,
            ),
            [source],
        )
    )
    monkeypatch.setattr(ai_content, "generate_news_digest", generate_digest)
    monkeypatch.setattr(ai_content, "classify_post_category", AsyncMock(return_value=("technology", None)))

    now = datetime(2026, 11, 19, 8, 1, tzinfo=VIETNAM_TZ)
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 1
    generate_digest.assert_awaited_once()

    async with SessionFactory() as db:
        run = await db.scalar(
            select(AIPostScheduleRun).where(
                AIPostScheduleRun.slot_date == now.date(),
                AIPostScheduleRun.slot_key == "morning-digest-0800",
            )
        )
        post = await db.scalar(select(Post))

    assert run.status == "posted"
    assert run.source_urls == [source.url]
    assert post.link_url is None
    assert source.url in post.content


async def test_ai_scheduler_uses_unused_fallback_when_topic_has_no_articles(monkeypatch):
    source = technology_candidate()
    fetch = AsyncMock(side_effect=[[], [source]])
    generate = AsyncMock(return_value=ai_content.ArticleDraft(
        title="Nghiên cứu công nghệ mới",
        content="Một báo cáo mới trình bày nghiên cứu về trí tuệ nhân tạo và các ứng dụng kỹ thuật liên quan. " * 2,
    ))
    monkeypatch.setattr(ai_content, "_rss_candidates", fetch)
    monkeypatch.setattr(ai_content, "_generate_article", generate)
    monkeypatch.setattr(ai_content, "classify_post_category", AsyncMock(return_value=("technology", None)))
    now = datetime(2026, 11, 19, 17, 31, tzinfo=VIETNAM_TZ)
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 1
    fetch.assert_any_await("all", 24, now=now)
    generate.assert_awaited_once_with(source)
    async with SessionFactory() as db:
        run = await db.scalar(select(AIPostScheduleRun))
        post = await db.scalar(select(Post))
    assert run.status == "posted"
    assert run.source_urls == [source.url]
    assert post.link_url == source.url


async def test_ai_scheduler_morning_digest_falls_back_to_article(monkeypatch):
    source = technology_candidate()
    monkeypatch.setattr(ai_content, "generate_news_digest", AsyncMock(side_effect=AppError("No news", 404)))
    fetch = AsyncMock(return_value=[source])
    monkeypatch.setattr(ai_content, "_rss_candidates", fetch)
    monkeypatch.setattr(ai_content, "_generate_article", AsyncMock(return_value=ai_content.ArticleDraft(
        title="Nghiên cứu công nghệ mới",
        content="Một báo cáo mới trình bày nghiên cứu về trí tuệ nhân tạo và các ứng dụng kỹ thuật liên quan. " * 2,
    )))
    monkeypatch.setattr(ai_content, "classify_post_category", AsyncMock(return_value=("technology", None)))
    now = datetime(2026, 11, 19, 8, 1, tzinfo=VIETNAM_TZ)
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 1
    fetch.assert_awaited_once_with("all", 24, now=now)
    async with SessionFactory() as db:
        run = await db.scalar(select(AIPostScheduleRun))
        post = await db.scalar(select(Post))
    assert run.status == "posted"
    assert post.link_url == source.url
    assert run.source_urls == [source.url]


async def test_ai_scheduler_fallback_does_not_reuse_source_and_failed_feeds_retry(monkeypatch):
    source = technology_candidate()
    monkeypatch.setattr(ai_content, "_rss_candidates", AsyncMock(side_effect=[[], [source]]))
    now = datetime(2026, 11, 19, 17, 31, tzinfo=VIETNAM_TZ)
    async with SessionFactory() as db:
        author = await ai_content._get_ai_user(db)
        db.add(Post(author_id=author.id, content="Existing", link_url=source.url))
        await db.commit()
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 1
    async with SessionFactory() as db:
        run = await db.scalar(select(AIPostScheduleRun))
    assert run.status == "skipped"

    monkeypatch.setattr(ai_content, "_rss_candidates", AsyncMock(side_effect=AppError("Feeds down", 502)))
    now = datetime(2026, 11, 19, 18, 31, tzinfo=VIETNAM_TZ)
    assert await ai_post_scheduler.run_due_ai_post_slots(now) == 0
    async with SessionFactory() as db:
        run = await db.scalar(select(AIPostScheduleRun).where(AIPostScheduleRun.slot_key == "weighted-1800"))
    assert run.status == "failed"
    assert run.next_attempt_at is not None
