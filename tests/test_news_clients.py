import httpx
import pytest

from app.core.config import settings
from app.integrations.news.devto_client import query_to_tag, search_devto
from app.integrations.news.hackernews_client import search_hackernews
from app.integrations.news.reddit_client import search_reddit
from app.integrations.news.rss_client import FeedConfig, parse_feed_config, search_rss
from app.integrations.news.schemas import NewsProviderError
from tests.conftest import mock_client

pytestmark = pytest.mark.anyio


# --- Hacker News --------------------------------------------------------------


async def test_hackernews_maps_and_filters():
    def handler(request: httpx.Request):
        assert request.url.params["query"] == "python"
        assert request.url.params["tags"] == "story"
        return httpx.Response(200, json={"hits": [
            {"objectID": "1", "title": "Python 3.15 released", "url": "https://python.org/315",
             "author": "guido", "created_at": "2026-12-01T10:00:00Z", "points": 300, "num_comments": 80},
            {"objectID": "2", "title": "Ask HN: Python jobs?", "url": None, "story_text": "<p>Hiring?</p>",
             "points": None, "num_comments": None},
            {"objectID": "3", "title": "Unrelated Rust post", "url": "https://rust.example"},
            {"objectID": "4", "title": None, "url": "https://no-title.example"},
        ]})

    async with mock_client(handler) as client:
        articles = await search_hackernews("python", 10, client)

    assert [a.external_id for a in articles] == ["1", "2"]
    first, ask = articles
    assert first.source == "hackernews" and first.points == 300 and first.comments == 80
    assert first.published_at.year == 2026
    assert ask.url == "https://news.ycombinator.com/item?id=2"
    assert ask.description == "Hiring?"
    assert ask.points == 0


async def test_hackernews_respects_limit():
    hits = [{"objectID": str(i), "title": f"Python tip {i}", "url": f"https://x.com/{i}"} for i in range(30)]
    async with mock_client(lambda r: httpx.Response(200, json={"hits": hits})) as client:
        assert len(await search_hackernews("python", 5, client)) == 5


@pytest.mark.parametrize("response, message", [
    (httpx.Response(500), "HTTP 500"),
    (httpx.Response(429, headers={"Retry-After": "30"}), "Rate limited"),
    (httpx.Response(200, text="not json"), "not valid JSON"),
])
async def test_hackernews_errors(response, message):
    async with mock_client(lambda r: response) as client:
        with pytest.raises(NewsProviderError, match=message):
            await search_hackernews("python", 5, client)


async def test_hackernews_timeout():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    async with mock_client(handler) as client:
        with pytest.raises(NewsProviderError, match="timed out"):
            await search_hackernews("python", 5, client)


# --- DEV.to -------------------------------------------------------------------


def devto_item(i, title, tags, **kw):
    return {"id": i, "title": title, "url": f"https://dev.to/u/{i}", "description": kw.get("desc", ""),
            "tag_list": tags, "user": {"name": "Ada", "username": "ada"},
            "published_at": "2026-12-01T00:00:00Z", "public_reactions_count": 12, "comments_count": 3}


@pytest.mark.parametrize("query, tag", [
    ("React", "react"), ("Next.js", "nextjs"), ("Machine Learning", "machinelearning"),
    ("AI", "ai"), ("FastAPI", "fastapi"), ("Python", "python"),
])
def test_devto_tag_mapping(query, tag):
    assert query_to_tag(query) == tag


async def test_devto_tag_results_and_fields():
    def handler(request):
        assert request.url.params["tag"] == "machinelearning"
        return httpx.Response(200, json=[
            devto_item(1, "Gradient boosting explained", ["machinelearning", "python"]),
            devto_item(2, "Untagged but no keyword", ["career"]),
            {"id": 3, "title": "Missing url"},
        ])

    async with mock_client(handler) as client:
        articles = await search_devto("Machine Learning", 10, client)

    assert [a.external_id for a in articles] == ["1"]
    article = articles[0]
    assert article.source == "devto" and article.author == "Ada"
    assert article.points == 12 and article.comments == 3
    assert article.tags == ["machinelearning", "python"]


async def test_devto_paginates_until_limit():
    pages = []

    def handler(request):
        page = int(request.url.params["page"])
        pages.append(page)
        return httpx.Response(200, json=[devto_item(page * 100 + i, f"Python {i}", ["python"]) for i in range(30)])

    async with mock_client(handler) as client:
        articles = await search_devto("python", 45, client)

    assert len(articles) == 45
    assert pages == [1, 2]


async def test_devto_multiword_falls_back_to_first_word_tag():
    seen_tags = []

    def handler(request):
        tag = request.url.params["tag"]
        seen_tags.append(tag)
        if tag == "reacthooks":
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[
            devto_item(1, "Custom hooks patterns", ["react"]),
            devto_item(2, "React server components", ["react"]),
        ])

    async with mock_client(handler) as client:
        articles = await search_devto("react hooks", 10, client)

    assert seen_tags[0] == "reacthooks" and "react" in seen_tags
    assert [a.external_id for a in articles] == ["1"]


# --- Reddit -------------------------------------------------------------------


def reddit_listing(*posts):
    return {"data": {"children": [{"kind": "t3", "data": p} for p in posts]}}


def reddit_post(pid, title, **kw):
    return {"id": pid, "name": f"t3_{pid}", "title": title, "permalink": f"/r/Python/comments/{pid}/x/",
            "subreddit": "Python", "author": "bob", "score": 42, "num_comments": 7,
            "created_utc": 1764590400, "is_self": False, "url": f"https://blog.example.com/{pid}", **kw}


async def test_reddit_public_search():
    def handler(request):
        assert request.url.host == "www.reddit.com"
        assert request.url.path == "/r/Python+programming/search.json"
        assert request.url.params["restrict_sr"] == "1"
        return httpx.Response(200, json=reddit_listing(
            reddit_post("a", "Python packaging in 2026"),
            reddit_post("b", "Python self post", is_self=True, selftext="Body text", author="[deleted]"),
            reddit_post("c", "Python NSFW", over_18=True),
            reddit_post("d", "Off topic"),
        ))

    async with mock_client(handler) as client:
        articles = await search_reddit("python", 10, client)

    assert [a.external_id for a in articles] == ["t3_a", "t3_b"]
    link, self_post = articles
    assert link.url == "https://blog.example.com/a" and link.points == 42 and link.comments == 7
    assert link.source_name == "r/Python"
    assert self_post.url == "https://www.reddit.com/r/Python/comments/b/x/"
    assert self_post.author is None and self_post.description == "Body text"


async def test_reddit_rate_limit_is_reported():
    async with mock_client(lambda r: httpx.Response(429)) as client:
        with pytest.raises(NewsProviderError, match="Rate limited"):
            await search_reddit("python", 10, client)


async def test_reddit_oauth_when_credentials_set(monkeypatch):
    monkeypatch.setattr(settings, "REDDIT_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "REDDIT_CLIENT_SECRET", "secret")

    def handler(request):
        if request.url.path == "/api/v1/access_token":
            assert request.headers["Authorization"].startswith("Basic ")
            return httpx.Response(200, json={"access_token": "tok"})
        assert request.url.host == "oauth.reddit.com"
        assert request.headers["Authorization"] == "Bearer tok"
        return httpx.Response(200, json=reddit_listing(reddit_post("a", "Python news")))

    async with mock_client(handler) as client:
        assert len(await search_reddit("python", 10, client)) == 1


async def test_reddit_oauth_failure(monkeypatch):
    monkeypatch.setattr(settings, "REDDIT_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "REDDIT_CLIENT_SECRET", "bad")

    async with mock_client(lambda r: httpx.Response(401)) as client:
        with pytest.raises(NewsProviderError, match="OAuth failed"):
            await search_reddit("python", 10, client)


# --- RSS ----------------------------------------------------------------------

RSS = b"""<?xml version="1.0"?>
<rss version="2.0"><channel><title>Feed</title>
<item><title>Python 4 roadmap</title><link>https://feed.example.com/p4</link>
<description>&lt;p&gt;Plans for Python&lt;/p&gt;</description><author>ed@example.com (Ed)</author>
<pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate><guid>p4</guid><category>Python</category></item>
<item><title>Python 4 roadmap (dup)</title><link>https://feed.example.com/p4?utm_source=rss</link></item>
<item><title>Gardening tips</title><link>https://feed.example.com/garden</link></item>
<item><title>No link Python</title></item>
</channel></rss>"""


def test_parse_feed_config():
    feeds = parse_feed_config("A|https://a.com/rss, https://b.com/feed , bad-entry, |ftp://x")
    assert feeds == [FeedConfig("A", "https://a.com/rss"), FeedConfig("b.com", "https://b.com/feed")]


async def test_rss_parses_filters_and_dedupes():
    async with mock_client(lambda r: httpx.Response(200, content=RSS)) as client:
        articles = await search_rss("python", 10, client, [FeedConfig("Feed", "https://feed.example.com/rss")])

    assert len(articles) == 1
    article = articles[0]
    assert article.title == "Python 4 roadmap"
    assert article.description == "Plans for Python"
    assert article.source == "rss" and article.source_name == "Feed"
    assert article.published_at.day == 1 and article.tags == ["python"]


async def test_rss_one_bad_feed_does_not_fail_others():
    def handler(request):
        if request.url.host == "bad.example.com":
            return httpx.Response(200, content=b"this is not xml <<<")
        return httpx.Response(200, content=RSS)

    feeds = [FeedConfig("Bad", "https://bad.example.com/rss"), FeedConfig("Good", "https://feed.example.com/rss")]
    async with mock_client(handler) as client:
        articles = await search_rss("python", 10, client, feeds)

    assert [a.source_name for a in articles] == ["Good"]


async def test_rss_all_feeds_failing_raises():
    async with mock_client(lambda r: httpx.Response(404)) as client:
        with pytest.raises(NewsProviderError, match="All configured RSS feeds failed"):
            await search_rss("python", 10, client, [FeedConfig("X", "https://x.example.com/rss")])
