"""Unified, deterministic retrieval across all news providers."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

import httpx

from app.core.config import settings
from app.features.news.constants import NewsSource
from app.integrations.news.devto_client import search_devto
from app.integrations.news.hackernews_client import search_hackernews
from app.integrations.news.reddit_client import search_reddit
from app.integrations.news.rss_client import search_rss
from app.integrations.news.schemas import NewsArticle, NewsProviderError
from app.integrations.news.utils import new_http_client, normalize_url

logger = logging.getLogger(__name__)

SearchFn = Callable[..., Awaitable[list[NewsArticle]]]

PROVIDERS: dict[NewsSource, SearchFn] = {
    NewsSource.HACKERNEWS: search_hackernews,
    NewsSource.DEVTO: search_devto,
    NewsSource.REDDIT: search_reddit,
    NewsSource.RSS: search_rss,
}


@dataclass
class ProviderError:
    source: str
    message: str


@dataclass
class CollectionResult:
    articles: list[NewsArticle] = field(default_factory=list)
    errors: list[ProviderError] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)


def enabled_sources() -> list[NewsSource]:
    enabled = []
    for name in settings.NEWS_ENABLED_SOURCES:
        try:
            enabled.append(NewsSource(name.lower()))
        except ValueError:
            logger.warning("Ignoring unknown news source in NEWS_ENABLED_SOURCES: %s", name)
    return enabled


def dedupe_articles(articles: list[NewsArticle]) -> list[NewsArticle]:
    """Drop repeats by normalized URL or by (source, external_id), keeping
    the first occurrence."""

    seen_urls: set[str] = set()
    seen_ids: set[tuple[str, str]] = set()
    unique: list[NewsArticle] = []

    for article in articles:
        url_key = normalize_url(article.url)
        id_key = (article.source, article.external_id)

        if url_key in seen_urls or id_key in seen_ids:
            continue

        seen_urls.add(url_key)
        seen_ids.add(id_key)
        unique.append(article)

    return unique


async def collect_articles(
    query: str,
    sources: list[NewsSource] | None = None,
    limit_per_source: int = 10,
    client: httpx.AsyncClient | None = None,
) -> CollectionResult:
    """Query each requested (and enabled) provider concurrently.

    A failing provider is recorded in ``errors``; results from the others
    are still returned.
    """

    available = enabled_sources()
    selected = [s for s in (sources or available) if s in available]
    result = CollectionResult(sources=[s.value for s in selected])

    if not selected or not query.strip():
        return result

    if client is None:
        async with new_http_client() as own_client:
            return await collect_articles(query, selected, limit_per_source, own_client)

    outcomes = await asyncio.gather(
        *(PROVIDERS[s](query.strip(), limit_per_source, client) for s in selected),
        return_exceptions=True,
    )

    collected: list[NewsArticle] = []

    for source, outcome in zip(selected, outcomes, strict=True):
        if isinstance(outcome, NewsProviderError):
            logger.warning("News provider %s failed: %s", source.value, outcome.message)
            result.errors.append(ProviderError(source.value, outcome.message))
        elif isinstance(outcome, BaseException):
            logger.exception("News provider %s raised unexpectedly", source.value, exc_info=outcome)
            result.errors.append(ProviderError(source.value, "Unexpected provider error"))
        else:
            collected.extend(outcome)

    result.articles = dedupe_articles(collected)
    return result
