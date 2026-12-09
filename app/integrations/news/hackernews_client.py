import httpx

from app.core.config import settings
from app.integrations.news.schemas import NewsArticle
from app.integrations.news.utils import (
    clean_text,
    get_json,
    is_relevant,
    new_http_client,
    parse_datetime,
    to_int,
)

SOURCE = "hackernews"
SOURCE_NAME = "Hacker News"
ITEM_URL = "https://news.ycombinator.com/item?id={}"


async def search_hackernews(
    query: str,
    limit: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[NewsArticle]:
    """Search Hacker News stories (Algolia API), newest first."""

    if client is None:
        async with new_http_client() as own_client:
            return await search_hackernews(query, limit, own_client)

    params = {
        "query": query,
        "tags": "story",
        # Over-fetch because the relevance filter drops loose matches.
        "hitsPerPage": min(max(limit * 3, 20), 100),
    }

    data = await get_json(client, SOURCE, settings.HACKERNEWS_SEARCH_URL, params=params)

    articles: list[NewsArticle] = []

    for hit in data.get("hits") or []:
        object_id = hit.get("objectID")
        title = clean_text(hit.get("title") or hit.get("story_title"), 300)
        description = clean_text(hit.get("story_text"))

        if not object_id or not title:
            continue

        if not is_relevant(title, description, query):
            continue

        discussion_url = ITEM_URL.format(object_id)

        articles.append(
            NewsArticle(
                external_id=str(object_id),
                title=title,
                # Ask/Show HN posts have no external link: use the HN thread.
                url=hit.get("url") or hit.get("story_url") or discussion_url,
                description=description or None,
                author=hit.get("author"),
                source=SOURCE,
                source_name=SOURCE_NAME,
                published_at=parse_datetime(hit.get("created_at")),
                points=to_int(hit.get("points")),
                comments=to_int(hit.get("num_comments")),
                extra={"discussion_url": discussion_url},
            )
        )

        if len(articles) >= limit:
            break

    return articles
