from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from app.features.news import collector, repository, service
from app.features.news.constants import NewsSource
from app.features.news.models import NewsArticleRecord
from app.integrations.ai.ollama_client import ArticleAnalysis, OllamaUnavailableError
from app.integrations.news.schemas import NewsProviderError
from app.workers import collect_news
from tests.factories import article, provider

pytestmark = pytest.mark.anyio


@pytest.fixture
def install(monkeypatch):
    def _install(**fns):
        mapping = {s: provider() for s in NewsSource}
        mapping.update({NewsSource(k): v for k, v in fns.items()})
        monkeypatch.setattr(collector, "PROVIDERS", mapping)

    return _install


@pytest.fixture
def ollama(monkeypatch):
    state = {"calls": 0, "down": False}

    async def fake(inputs, client=None):
        state["calls"] += 1
        if state["down"]:
            raise OllamaUnavailableError("down")
        return {i: ArticleAnalysis(category="Backend", summary=f"About {a.title}", takeaways=["t"], why_useful="w")
                for i, a in enumerate(inputs)}

    monkeypatch.setattr(service, "analyze_articles", fake)
    return state


def total(db):
    return db.scalar(select(func.count()).select_from(NewsArticleRecord))


async def test_search_persists_and_reports_errors(db, install, ollama):
    install(hackernews=provider(article(1), article(2)), reddit=provider(error=NewsProviderError("reddit", "HTTP 403")))

    outcome = await service.search_news(db, query="python", sources=None, category=None, page=1, limit=10)

    assert outcome.page.total == 2 and total(db) == 2
    assert outcome.errors == [{"source": "reddit", "message": "HTTP 403"}]
    assert ollama["calls"] == 0  # summarize defaults to off


async def test_search_page_two_does_not_refetch(db, install, ollama):
    calls: list = []
    install(hackernews=provider(*[article(i) for i in range(5)], calls=calls))

    await service.search_news(db, query="python", sources=None, category=None, page=1, limit=3)
    outcome = await service.search_news(db, query="python", sources=None, category=None, page=2, limit=3)

    assert len(calls) == 1
    assert len(outcome.page.items) == 2 and outcome.page.total == 5


async def test_search_with_summaries(db, install, ollama):
    install(hackernews=provider(article(1)))
    outcome = await service.search_news(
        db, query="python", sources=None, category="Backend", page=1, limit=10, summarize=True
    )
    assert outcome.page.items[0].summary == "About Python release notes"


async def test_collection_run_dedupes_and_records_stats(db, install, ollama):
    shared = article(1)
    install(hackernews=provider(shared, article(2)), devto=provider(article(3, source="devto")))

    run = service.start_collection(db, trigger="scheduled", topics=["Python", "AI"], triggered_by=None)
    await service.execute_collection(db, run)

    assert run.status == "succeeded"
    assert run.stats["fetched"] == 6 and run.stats["unique"] == 3 and run.stats["inserted"] == 3
    assert run.stats["ai_summarized"] == 3 and total(db) == 3

    # Second run must not duplicate anything or re-summarize.
    ollama["calls"] = 0
    run2 = service.start_collection(db, trigger="scheduled", topics=["Python"], triggered_by=None)
    await service.execute_collection(db, run2)
    assert run2.stats["inserted"] == 0 and total(db) == 3 and ollama["calls"] == 0


async def test_collection_partial_when_ollama_down(db, install, ollama):
    ollama["down"] = True
    install(hackernews=provider(article(1)), rss=provider(error=NewsProviderError("rss", "All configured RSS feeds failed")))

    run = service.start_collection(db, trigger="manual", topics=["Python"], triggered_by="admin")
    await service.execute_collection(db, run)

    assert run.status == "partial" and run.stats["ai_status"] == "unavailable"
    assert run.errors == [{"topic": "Python", "source": "rss", "message": "All configured RSS feeds failed"}]
    assert total(db) == 1


async def test_collection_failed_when_everything_fails(db, install, ollama):
    install(**{s.value: provider(error=NewsProviderError(s.value, "down")) for s in NewsSource})
    run = service.start_collection(db, trigger="manual", topics=["Python"], triggered_by=None)
    await service.execute_collection(db, run)
    assert run.status == "failed"


async def test_worker_skips_when_already_ran_today(session_factory, install, ollama):
    calls: list = []
    install(hackernews=provider(article(1), calls=calls))

    assert await collect_news.run([], session_factory) == 0
    assert await collect_news.run([], session_factory) == 0
    assert len(calls) == 2  # two topics, one run only

    assert await collect_news.run(["--force", "--topics", "Rust"], session_factory) == 0
    assert calls[-1] == "Rust"


async def test_worker_exits_2_when_run_active(session_factory, install, ollama):
    install()
    db = session_factory()
    repository.start_run(db, "manual", ["x"], None, stale_minutes=60)
    db.close()
    assert await collect_news.run(["--force"], session_factory) == 2


async def test_worker_backfill(session_factory, ollama):
    db = session_factory()
    repository.upsert_articles(db, [article(1), article(2)])
    db.close()

    assert await collect_news.run(["--backfill-summaries", "1"], session_factory) == 0
    db = session_factory()
    assert len(repository.articles_missing_ai(db, 10)) == 1
    db.close()


async def test_stale_running_row_does_not_block_worker(session_factory, install, ollama):
    install(hackernews=provider(article(1)))
    db = session_factory()
    stuck = repository.start_run(db, "manual", ["x"], None, stale_minutes=60)
    stuck.started_at = datetime.now(timezone.utc) - timedelta(hours=5)
    db.commit()
    db.close()
    assert await collect_news.run(["--force"], session_factory) == 0
