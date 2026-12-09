import logging

import httpx

from app.core.config import settings
from app.integrations.news.schemas import NewsArticle, NewsProviderError
from app.integrations.news.utils import (
    clean_text,
    get_json,
    is_relevant,
    new_http_client,
    parse_datetime,
    to_int,
)

logger = logging.getLogger(__name__)

SOURCE = "reddit"
PUBLIC_BASE_URL = "https://www.reddit.com"
OAUTH_BASE_URL = "https://oauth.reddit.com"
TOKEN_URL = "https://www.reddit.com/api/v1/access_token"


async def search_reddit(
    query: str,
    limit: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[NewsArticle]:
    """Search the configured technical subreddits.

    Without REDDIT_CLIENT_ID/SECRET this uses Reddit's public JSON endpoints,
    which are rate limited and frequently return 403/429 from cloud hosts.
    Those failures surface as NewsProviderError; they are never hidden.
    """

    if client is None:
        async with new_http_client() as own_client:
            return await search_reddit(query, limit, own_client)

    subreddits = "+".join(settings.REDDIT_SUBREDDITS)
    if not subreddits:
        return []

    headers: dict[str, str] = {}
    base_url = PUBLIC_BASE_URL

    if settings.REDDIT_CLIENT_ID and settings.REDDIT_CLIENT_SECRET:
        headers["Authorization"] = f"Bearer {await _get_app_token(client)}"
        base_url = OAUTH_BASE_URL

    path = "/search" if base_url == OAUTH_BASE_URL else "/search.json"
    data = await get_json(
        client,
        SOURCE,
        f"{base_url}/r/{subreddits}{path}",
        params={
            "q": query,
            "restrict_sr": "1",
            "sort": "new",
            "t": "month",
            "limit": min(max(limit * 3, 25), 100),
            "raw_json": "1",
        },
        headers=headers,
    )

    children = ((data or {}).get("data") or {}).get("children") or []
    articles: list[NewsArticle] = []

    for child in children:
        post = child.get("data") or {}
        article = _to_article(post, query)
        if article:
            articles.append(article)
        if len(articles) >= limit:
            break

    return articles


def _to_article(post: dict, query: str) -> NewsArticle | None:
    post_id = post.get("id")
    title = clean_text(post.get("title"), 300)
    permalink = post.get("permalink")

    if not post_id or not title or not permalink:
        return None

    if post.get("over_18") or post.get("stickied") or post.get("removed_by_category"):
        return None

    description = clean_text(post.get("selftext"))
    if not is_relevant(title, description, query):
        return None

    discussion_url = f"{PUBLIC_BASE_URL}{permalink}"
    url = discussion_url if post.get("is_self") else (post.get("url") or discussion_url)
    subreddit = post.get("subreddit") or ""
    author = post.get("author")

    return NewsArticle(
        external_id=str(post.get("name") or post_id),
        title=title,
        url=url,
        description=description or None,
        author=None if author in (None, "[deleted]") else author,
        source=SOURCE,
        source_name=f"r/{subreddit}" if subreddit else "Reddit",
        published_at=parse_datetime(post.get("created_utc")),
        points=to_int(post.get("score")),
        comments=to_int(post.get("num_comments")),
        tags=[post["link_flair_text"].lower()] if post.get("link_flair_text") else [],
        extra={"discussion_url": discussion_url, "subreddit": subreddit},
    )


async def _get_app_token(client: httpx.AsyncClient) -> str:
    """Application-only OAuth token (client credentials grant)."""

    try:
        response = await client.post(
            TOKEN_URL,
            data={"grant_type": "client_credentials"},
            auth=(settings.REDDIT_CLIENT_ID, settings.REDDIT_CLIENT_SECRET),
        )
    except httpx.HTTPError as exc:
        raise NewsProviderError(SOURCE, f"OAuth request failed: {type(exc).__name__}") from exc

    if response.status_code >= 400:
        raise NewsProviderError(SOURCE, f"OAuth failed with HTTP {response.status_code}")

    token = response.json().get("access_token")
    if not token:
        raise NewsProviderError(SOURCE, "OAuth response did not include an access token")

    return token
