from datetime import datetime, timezone
import time

from app.features.news.categorizer import categorize
from app.features.news.collector import dedupe_articles
from app.features.news.constants import NewsCategory
from app.integrations.news.schemas import NewsArticle
from app.integrations.news.utils import clean_text, is_relevant, normalize_url, parse_datetime


def make(url, source="hackernews", external_id="1", title="Python news"):
    return NewsArticle(external_id=external_id, title=title, url=url, source=source, source_name=source)


class TestRelevance:
    def test_requires_every_keyword(self):
        assert is_relevant("FastAPI 1.0 released", "Python web framework", "python fastapi")
        assert not is_relevant("FastAPI 1.0 released", "", "python fastapi")

    def test_whole_words_only(self):
        assert not is_relevant("Reactive streams in Java", None, "react")
        assert is_relevant("What's new in React 20", None, "react")

    def test_dotted_keywords(self):
        assert is_relevant("Next.js 16 ships", None, "next.js")
        assert not is_relevant("Next steps for Rust", None, "next.js")

    def test_case_insensitive(self):
        assert is_relevant("AI agents in production", None, "ai")


class TestNormalizeUrl:
    def test_equivalent_urls_match(self):
        a = normalize_url("http://www.Example.com/post/?utm_source=x&b=2&a=1#comments")
        b = normalize_url("https://example.com/post?a=1&b=2")
        assert a == b

    def test_meaningful_query_kept(self):
        assert normalize_url("https://news.ycombinator.com/item?id=1") != normalize_url(
            "https://news.ycombinator.com/item?id=2"
        )


class TestDedupe:
    def test_same_url_across_sources(self):
        articles = [
            make("https://blog.example.com/a", "hackernews", "1"),
            make("https://www.blog.example.com/a/?utm_medium=rss", "reddit", "t3_x"),
        ]
        assert [a.source for a in dedupe_articles(articles)] == ["hackernews"]

    def test_same_source_id(self):
        articles = [make("https://a.com/1", "devto", "7"), make("https://a.com/2", "devto", "7")]
        assert len(dedupe_articles(articles)) == 1

    def test_distinct_kept(self):
        articles = [make("https://a.com/1", external_id="1"), make("https://a.com/2", external_id="2")]
        assert len(dedupe_articles(articles)) == 2


def test_clean_text_strips_html_and_truncates():
    assert clean_text("<p>Hello&nbsp;<b>world</b></p>") == "Hello world"
    assert len(clean_text("x" * 2000, max_length=100)) == 100
    assert clean_text(None) == ""


def test_parse_datetime_formats():
    expected = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)
    assert parse_datetime("2026-01-02T03:04:05Z") == expected
    assert parse_datetime(expected.timestamp()) == expected
    assert parse_datetime(time.gmtime(expected.timestamp())) == expected
    assert parse_datetime("not a date") is None
    assert parse_datetime(None) is None


def test_rule_categorizer():
    assert categorize("Training a model with PyTorch") == NewsCategory.MACHINE_LEARNING
    assert categorize("Building LLM agents") == NewsCategory.AI
    assert categorize("Postgres 19 performance") == NewsCategory.DATABASE
    assert categorize("Kubernetes upgrade guide") == NewsCategory.DEVOPS
    assert categorize("React compiler deep dive") == NewsCategory.FRONTEND
    assert categorize("FastAPI dependency tricks") == NewsCategory.BACKEND
    assert categorize("A history of the transistor") == NewsCategory.GENERAL
