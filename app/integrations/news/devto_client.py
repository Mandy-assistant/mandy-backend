import re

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

SOURCE = "devto"
SOURCE_NAME = "DEV.to"
PER_PAGE = 30
MAX_PAGES = 3

# DEV.to has no free-text search in its public API, only tag filtering.
# Results are therefore "articles tagged X", not a full-text search.
TAG_ALIASES = {
    "next.js": "nextjs",
    "next": "nextjs",
    "machine learning": "machinelearning",
    "ml": "machinelearning",
    "artificial intelligence": "ai",
    "node.js": "node",
    "nodejs": "node",
    "react.js": "react",
    "reactjs": "react",
    "golang": "go",
    "k8s": "kubernetes",
}


def query_to_tag(query: str) -> str:
    """Map a topic to a DEV.to tag (lowercase alphanumerics only)."""

    normalized = " ".join(query.lower().split())
    alias = TAG_ALIASES.get(normalized)

    if alias:
        return alias

    return re.sub(r"[^a-z0-9]", "", normalized)


async def search_devto(
    query: str,
    limit: int = 10,
    client: httpx.AsyncClient | None = None,
) -> list[NewsArticle]:
    """Fetch recent DEV.to articles for the tag matching ``query``.

    A multi-word query that is not itself a tag (e.g. "react hooks") falls
    back to the first word as the tag, keeping only articles whose title,
    description or tags contain every query word.
    """

    if client is None:
        async with new_http_client() as own_client:
            return await search_devto(query, limit, own_client)

    tag = query_to_tag(query)
    if not tag:
        return []

    articles = await _fetch_tag(client, tag, query, limit, require_match=False)

    keywords = query.lower().split()
    if not articles and len(keywords) > 1:
        first_tag = query_to_tag(keywords[0])
        if first_tag and first_tag != tag:
            articles = await _fetch_tag(client, first_tag, query, limit, require_match=True)

    return articles


async def _fetch_tag(
    client: httpx.AsyncClient,
    tag: str,
    query: str,
    limit: int,
    require_match: bool,
) -> list[NewsArticle]:
    articles: list[NewsArticle] = []
    seen: set[str] = set()

    for page in range(1, MAX_PAGES + 1):
        data = await get_json(
            client,
            SOURCE,
            settings.DEVTO_ARTICLES_URL,
            params={"tag": tag, "per_page": PER_PAGE, "page": page},
            headers={"Accept": "application/vnd.forem.api-v1+json"},
        )

        if not isinstance(data, list) or not data:
            break

        for item in data:
            article = _to_article(item, tag, query, require_match)
            if article and article.external_id not in seen:
                seen.add(article.external_id)
                articles.append(article)

            if len(articles) >= limit:
                return articles

        if len(data) < PER_PAGE:
            break

    return articles


def _to_article(
    item: dict, tag: str, query: str, require_match: bool
) -> NewsArticle | None:
    article_id = item.get("id")
    title = clean_text(item.get("title"), 300)
    url = item.get("url") or item.get("canonical_url")

    if not article_id or not title or not url:
        return None

    description = clean_text(item.get("description"))
    tags = item.get("tag_list") or []
    if isinstance(tags, str):
        tags = [t.strip() for t in tags.split(",") if t.strip()]
    tags = [str(t).lower() for t in tags]

    tagged = tag in tags
    if require_match or not tagged:
        if not is_relevant(title, f"{description} {' '.join(tags)}", query):
            return None

    user = item.get("user") or {}

    return NewsArticle(
        external_id=str(article_id),
        title=title,
        url=url,
        description=description or None,
        author=user.get("name") or user.get("username"),
        source=SOURCE,
        source_name=SOURCE_NAME,
        published_at=parse_datetime(item.get("published_at") or item.get("published_timestamp")),
        points=to_int(item.get("public_reactions_count") or item.get("positive_reactions_count")),
        comments=to_int(item.get("comments_count")),
        tags=tags,
        extra={"devto_tag": tag, "reading_time_minutes": item.get("reading_time_minutes")},
    )
