from datetime import datetime, timezone

from app.integrations.news.schemas import NewsArticle


def article(i: int, title: str = "Python release notes", source: str = "hackernews", **kw) -> NewsArticle:
    return NewsArticle(
        external_id=str(i),
        title=title,
        url=kw.pop("url", f"https://example.com/{source}/{i}"),
        source=source,
        source_name=kw.pop("source_name", source),
        published_at=kw.pop("published_at", datetime(2026, 12, 1, i % 24, tzinfo=timezone.utc)),
        **kw,
    )


def provider(*articles, error: Exception | None = None, calls: list | None = None):
    async def search(query, limit, client=None):
        if calls is not None:
            calls.append(query)
        if error:
            raise error
        return list(articles)[:limit]

    return search
