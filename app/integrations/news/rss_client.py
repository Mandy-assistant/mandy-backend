import asyncio
import logging
from dataclasses import dataclass

import feedparser
import httpx

from app.core.config import settings
from app.integrations.news.schemas import NewsArticle, NewsProviderError
from app.integrations.news.utils import (
    clean_text,
    get_response,
    is_relevant,
    new_http_client,
    normalize_url,
    parse_datetime,
)

logger = logging.getLogger(__name__)

SOURCE = "rss"


@dataclass(frozen=True)
class FeedConfig:
    name: str
    url: str


def parse_feed_config(raw: str) -> list[FeedConfig]:
    """Parse "Name|https://url, Other|https://url2" into feed configs.

    Entries without a name use the URL's host as the name.
    """

    feeds: list[FeedConfig] = []

    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue

        name, _, url = entry.rpartition("|")
        url = url.strip()

        if not url.startswith(("http://", "https://")):
            logger.warning("Ignoring invalid RSS feed entry: %r", entry)
            continue

        feeds.append(FeedConfig(name=name.strip() or httpx.URL(url).host, url=url))

    return feeds


async def search_rss(
    query: str,
    limit: int = 10,
    client: httpx.AsyncClient | None = None,
    feeds: list[FeedConfig] | None = None,
) -> list[NewsArticle]:
    """Fetch all configured feeds concurrently and keep entries matching
    ``query``. A broken feed is logged and skipped; the provider only fails
    when every feed fails."""

    if client is None:
        async with new_http_client() as own_client:
            return await search_rss(query, limit, own_client, feeds)

    feeds = parse_feed_config(settings.RSS_FEEDS) if feeds is None else feeds
    if not feeds:
        return []

    results = await asyncio.gather(
        *(_fetch_feed(client, feed) for feed in feeds), return_exceptions=True
    )

    articles: list[NewsArticle] = []
    seen_urls: set[str] = set()
    failures = 0

    for feed, result in zip(feeds, results, strict=True):
        if isinstance(result, BaseException):
            failures += 1
            logger.warning("RSS feed %s failed: %s", feed.name, result)
            continue

        for article in result:
            key = normalize_url(article.url)
            if key in seen_urls:
                continue
            if not is_relevant(article.title, f"{article.description or ''} {' '.join(article.tags)}", query):
                continue
            seen_urls.add(key)
            articles.append(article)

    if failures == len(feeds):
        raise NewsProviderError(SOURCE, "All configured RSS feeds failed")

    articles.sort(
        key=lambda a: a.published_at.timestamp() if a.published_at else 0,
        reverse=True,
    )
    return articles[:limit]


async def _fetch_feed(client: httpx.AsyncClient, feed: FeedConfig) -> list[NewsArticle]:
    response = await get_response(client, SOURCE, feed.url)
    parsed = feedparser.parse(response.content)

    if parsed.bozo and not parsed.entries:
        raise NewsProviderError(SOURCE, f"Invalid feed: {feed.name}")

    articles: list[NewsArticle] = []

    for entry in parsed.entries:
        link = entry.get("link")
        title = clean_text(entry.get("title"), 300)

        if not link or not title:
            continue

        tags = [
            str(tag.get("term")).lower()
            for tag in entry.get("tags") or []
            if tag.get("term")
        ]

        articles.append(
            NewsArticle(
                external_id=str(entry.get("id") or link),
                title=title,
                url=link,
                description=clean_text(entry.get("summary") or entry.get("description")) or None,
                author=entry.get("author") or None,
                source=SOURCE,
                source_name=feed.name,
                published_at=parse_datetime(
                    entry.get("published_parsed") or entry.get("updated_parsed")
                ),
                tags=tags[:10],
                extra={"feed_name": feed.name, "feed_url": feed.url},
            )
        )

    return articles
