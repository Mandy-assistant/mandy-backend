import pytest

from app.core.config import settings
from app.features.news import collector
from app.features.news.constants import NewsSource
from app.integrations.news.schemas import NewsProviderError
from tests.factories import article, provider

pytestmark = pytest.mark.anyio


@pytest.fixture
def providers(monkeypatch):
    def install(**fns):
        mapping = {NewsSource(k): v for k, v in fns.items()}
        for source in NewsSource:
            mapping.setdefault(source, provider())
        monkeypatch.setattr(collector, "PROVIDERS", mapping)

    return install


async def test_merges_and_dedupes_across_providers(providers):
    shared_url = "https://blog.example.com/post"
    providers(
        hackernews=provider(article(1, url=shared_url), article(2)),
        reddit=provider(article(3, source="reddit", url=shared_url + "?utm_source=reddit")),
        devto=provider(article(4, source="devto")),
    )

    result = await collector.collect_articles("python")

    assert {(a.source, a.external_id) for a in result.articles} == {
        ("hackernews", "1"), ("hackernews", "2"), ("devto", "4"),
    }
    assert result.errors == []


async def test_one_provider_failing_keeps_others(providers):
    providers(
        hackernews=provider(article(1)),
        reddit=provider(error=NewsProviderError("reddit", "HTTP 403")),
        rss=provider(error=RuntimeError("boom")),
    )

    result = await collector.collect_articles("python")

    assert [a.external_id for a in result.articles] == ["1"]
    assert {(e.source, e.message) for e in result.errors} == {
        ("reddit", "HTTP 403"), ("rss", "Unexpected provider error"),
    }


async def test_source_filter_and_disabled_sources(providers, monkeypatch):
    calls: list = []
    providers(hackernews=provider(article(1), calls=calls), devto=provider(article(2, source="devto"), calls=calls))
    monkeypatch.setattr(settings, "NEWS_ENABLED_SOURCES", ["hackernews", "devto", "bogus"])

    result = await collector.collect_articles("python", [NewsSource.DEVTO, NewsSource.REDDIT])

    assert result.sources == ["devto"]
    assert [a.source for a in result.articles] == ["devto"]
    assert len(calls) == 1


async def test_blank_query_does_nothing(providers):
    calls: list = []
    providers(hackernews=provider(article(1), calls=calls))
    result = await collector.collect_articles("   ")
    assert result.articles == [] and calls == []
